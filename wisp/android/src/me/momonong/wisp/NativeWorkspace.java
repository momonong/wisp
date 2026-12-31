package me.momonong.wisp;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.style.ForegroundColorSpan;
import android.text.style.RelativeSizeSpan;
import android.text.style.StyleSpan;
import android.text.style.TypefaceSpan;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.widget.*;

import me.momonong.wisp.ProjectDirectory.Folds;
import me.momonong.wisp.ProjectDirectory.Project;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Authenticated, native Android navigation. Only the optional full workspace uses a browser. */
final class NativeWorkspace {
    enum Page {
        HOME,
        PROJECT,
        ARCHIVED,
        CATALOGUE,
        CHAT,
        CARDS,
        CARD,
        DOCUMENT
    }

    interface Result {
        void accept(JSONObject value) throws Exception;
    }

    private final Activity app;
    private final FrameLayout screen;
    private final Runnable settings, full, unlock;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private static final String PENDING_CHAT = "project-chat-creation";

    private String categoryFilter;
    private String projectQuery = "";
    private Button categoryButton;
    private final SharedPreferences categoryFolds;
    private String pairingId;
    private String foldWorkspace;
    private Folds folds;
    private boolean sharedFolds, foldBusy;
    private final ExecutorService foldWorker = Executors.newSingleThreadExecutor();
    private final Runnable foldPoll = this::syncFolds;

    private static final Project UNFILED = new Project(null, "未分類");

    private final LinkedHashMap<String, Project> projects = new LinkedHashMap<>();
    private final LinkedHashMap<String, JSONObject> conversations = new LinkedHashMap<>();
    private final LinkedHashMap<String, LinearLayout> archiveFolders = new LinkedHashMap<>();
    private final SharedPreferences operations;
    private WorkspaceApi api;
    private Page page = Page.HOME;
    private JSONObject card, document;
    private String cardTitle;
    private final ArrayList<Integer> cardOffsets = new ArrayList<>();
    private Project project;
    private String sid = "", title = "", draft = "", transcript = "";
    private int turn, next = -1, messageLimit = 60;
    private boolean sending,
            active,
            cardFromCatalogue,
            projectsLoaded,
            archivedChat,
            pendingChatRow;
    private AlertDialog projectDialog;
    private LinearLayout layout, top, body, footer;
    private ScrollView scroll;
    private EditText editor;
    private TextView status;

    NativeWorkspace(
            Activity app, FrameLayout screen, Runnable settings, Runnable full, Runnable unlock) {
        this.app = app;
        this.screen = screen;
        this.settings = settings;
        this.full = full;
        this.unlock = unlock;
        operations = app.getSharedPreferences("wisp-submissions", Context.MODE_PRIVATE);
        categoryFolds = app.getSharedPreferences("wisp-category-folds", Context.MODE_PRIVATE);
    }

    void open(String cookies, String pairingId) {
        this.pairingId = pairingId;
        foldWorkspace = categoryFolds.getString(pairingId + ":workspace", null);
        folds = new Folds(
                categoryFolds.getLong(pairingId + ":revision", -1),
                categoryFolds.getStringSet(pairingId, Collections.emptySet()),
                categoryFolds.getStringSet(pairingId + ":edits", Collections.emptySet()));
        sharedFolds = foldBusy = false;
        api = new WorkspaceApi(cookies);
        active = true;
        projectsLoaded = false;
        draw();
    }

    void lock() {
        rememberDraft();
        active = false;
        if (projectDialog != null) projectDialog.dismiss();
        turn++;
        main.removeCallbacks(poll);
        main.removeCallbacks(foldPoll);
        if (api != null) api.close();
        api = null;
        editor = null;
        screen.removeAllViews();
    }

    void destroy() {
        lock();
        worker.shutdownNow();
        foldWorker.shutdownNow();
    }

    void rememberDraft() {
        if (editor != null) draft = editor.getText().toString();
    }

    boolean back() {
        if (!active || page == Page.HOME) return false;
        if (page == Page.DOCUMENT) page = Page.CARD;
        else if (page == Page.CARD) page = cardFromCatalogue ? Page.CATALOGUE : Page.CARDS;
        else if (page == Page.CARDS) page = Page.CHAT;
        else if (page == Page.CHAT) {
            rememberDraft();
            page = archivedChat ? Page.ARCHIVED : Page.PROJECT;
            draw();
            if (!archivedChat) refreshConversation();
            return true;
        } else page = Page.HOME;
        draw();
        return true;
    }

    private int dp(float n) {
        return Math.round(n * app.getResources().getDisplayMetrics().density);
    }

    private int color(int id) {
        return app.getColor(id);
    }

    private LinearLayout column() {
        LinearLayout v = new LinearLayout(app);
        v.setOrientation(LinearLayout.VERTICAL);
        return v;
    }

    private LinearLayout row() {
        LinearLayout v = new LinearLayout(app);
        v.setGravity(Gravity.CENTER_VERTICAL);
        return v;
    }

    private TextView text(String s, int size, boolean bold) {
        TextView v = new TextView(app);
        v.setText(s);
        v.setTextSize(size);
        v.setTextColor(color(R.color.entry_ink));
        if (bold) v.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        v.setGravity(Gravity.CENTER_VERTICAL);
        return v;
    }

    private Button button(String label, Runnable click) {
        Button b = new Button(app, null, android.R.attr.borderlessButtonStyle);
        b.setAllCaps(false);
        b.setText(label);
        b.setTextSize(15);
        b.setMinHeight(dp(48));
        b.setTextColor(color(R.color.entry_green));
        b.setOnClickListener(v -> click.run());
        return b;
    }

    private void line(LinearLayout where) {
        View v = new View(app);
        v.setBackgroundColor(color(R.color.entry_rule));
        where.addView(v, new LinearLayout.LayoutParams(-1, dp(1)));
    }

    private void heading(LinearLayout parent, String label) {
        TextView h = text(label, 20, true);
        h.setPadding(0, dp(14), 0, dp(6));
        parent.addView(h);
    }

    private void item(LinearLayout where, String label, String detail, Runnable click) {
        item(where, label, detail, false, click);
    }

    private void item(
            LinearLayout where, String label, String detail, boolean compact, Runnable click) {
        line(where);
        LinearLayout r = row();
        r.setPadding(dp(2), dp(10), dp(3), dp(10));
        r.setMinimumHeight(dp(60));
        View lamp = new View(app);
        lamp.setBackgroundColor(color(R.color.entry_green));
        r.addView(lamp, new LinearLayout.LayoutParams(dp(7), dp(7)));
        LinearLayout copy = column();
        copy.setPadding(dp(12), 0, dp(8), 0);
        TextView name = text(label, 16, true);
        if (compact) {
            name.setSingleLine(true);
            name.setEllipsize(TextUtils.TruncateAt.END);
        }
        copy.addView(name);
        if (!detail.isEmpty()) {
            TextView hint = text(detail, 13, false);
            hint.setTextColor(color(R.color.entry_muted));
            if (compact) {
                hint.setSingleLine(true);
                hint.setEllipsize(TextUtils.TruncateAt.END);
            }
            copy.addView(hint);
        }
        r.addView(copy, new LinearLayout.LayoutParams(0, -2, 1));
        r.addView(text("›", 23, false));
        r.setFocusable(true);
        r.setOnClickListener(v -> click.run());
        where.addView(r);
    }

    private void brand() {
        LinearLayout monitor = row();
        monitor.setBackgroundResource(R.drawable.monitor);
        monitor.setPadding(dp(12), dp(5), dp(6), dp(5));
        ImageView logo = new ImageView(app);
        logo.setImageResource(R.drawable.wisp_wordmark);
        logo.setContentDescription("Wisp");
        logo.setScaleType(ImageView.ScaleType.FIT_START);
        monitor.addView(logo, new LinearLayout.LayoutParams(dp(63), dp(20)));
        monitor.addView(new View(app), new LinearLayout.LayoutParams(0, 1, 1));
        ImageView mascot = new ImageView(app);
        mascot.setImageResource(R.drawable.wisp_icon);
        monitor.addView(mascot, new LinearLayout.LayoutParams(dp(32), dp(32)));
        top.addView(monitor, new LinearLayout.LayoutParams(dp(120), dp(44)));
        top.addView(new View(app), new LinearLayout.LayoutParams(0, 1, 1));
    }

    private void draw() {
        turn++;
        main.removeCallbacks(poll);
        main.removeCallbacks(foldPoll);
        editor = null;
        layout = column();
        layout.setBackgroundColor(color(R.color.entry_paper));
        top = row();
        top.setPadding(dp(6), 0, dp(6), 0);
        layout.addView(top);
        if (page == Page.HOME) {
            top.setPadding(dp(14), dp(6), dp(6), 0);
            brand();
        } else {
            top.addView(button("返回", this::back));
            String label = page == Page.PROJECT ? project.name
                    : page == Page.ARCHIVED ? "已封存對話"
                    : page == Page.CATALOGUE ? "我的任務" : title;
            TextView barTitle = text(label, 17, true);
            barTitle.setSingleLine(true);
            barTitle.setEllipsize(TextUtils.TruncateAt.END);
            barTitle.setPadding(dp(8), 0, 0, 0);
            top.addView(barTitle, new LinearLayout.LayoutParams(0, -2, 1));
        }
        top.addView(button("手機設定", settings));
        Button more = button("⋮", () -> {});
        more.setMinWidth(dp(44));
        more.setContentDescription("其他操作");
        more.setOnClickListener(
                v -> {
                    PopupMenu menu = new PopupMenu(app, more);
                    if (page == Page.HOME) menu.getMenu().add(1, 1, 0, "更新專案");
                    menu.getMenu().add("完整工作區");
                    menu.setOnMenuItemClickListener(
                            i -> {
                                if (i.getItemId() == 1) {
                                    loadProjects(0, null);
                                    return true;
                                }
                                rememberDraft();
                                full.run();
                                return true;
                            });
                    menu.show();
                });
        top.addView(more);
        if (page == Page.HOME) projectTools();
        line(layout);
        scroll = new ScrollView(app);
        body = column();
        body.setPadding(dp(18), dp(12), dp(18), dp(20));
        scroll.addView(body);
        layout.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        status = text("", 14, false);
        status.setPadding(dp(16), dp(4), dp(16), dp(4));
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        status.setVisibility(View.GONE);
        layout.addView(status);
        footer = column();
        layout.addView(footer);
        screen.removeAllViews();
        screen.addView(layout);
        if (page == Page.HOME || page == Page.PROJECT) {
            renderProjects();
            if (!projectsLoaded) loadProjects(0, null);
            else if (page == Page.HOME) syncFolds();
        } else if (page == Page.CATALOGUE) catalogue(0);
        else if (page == Page.ARCHIVED) archive(0);
        else if (page == Page.CHAT) chat();
        else if (page == Page.CARDS) cards();
        else if (page == Page.CARD) details();
        else loadDocument();
    }

    private void notice(String s) {
        status.setText(s);
        status.setVisibility(s.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private void fetch(Callable<JSONObject> work, Result done, Runnable retry) {
        int current = turn;
        worker.execute(
                () -> {
                    try {
                        JSONObject result = work.call();
                        main.post(
                                () -> {
                                    if (!active || current != turn) return;
                                    try {
                                        done.accept(result);
                                    } catch (Exception malformed) {
                                        error("工作區回覆的資料格式無法讀取。", retry);
                                    }
                                });
                    } catch (Exception e) {
                        main.post(
                                () -> {
                                    if (!active || current != turn) return;
                                    if (e instanceof WorkspaceApi.SignedOut)
                                        error("登入已到期。請用指紋再開啟工作區。", unlock);
                                    else if (page == Page.CARDS)
                                        error(
                                                "無法讀取這段對話的任務卡。請重新讀取，或回首頁查看「我的任務」。",
                                                retry);
                                    else error("目前無法讀取 4090 的資料。", retry);
                                });
                    }
                });
    }

    private void error(String reason, Runnable retry) {
        notice(reason);
        footer.addView(button(retry == unlock ? "用指紋解鎖" : "重新讀取", retry));
    }

    private void loadProjects(int offset, Runnable onComplete) {
        WorkspaceApi connection = api;
        if (page == Page.HOME || page == Page.PROJECT) footer.removeAllViews();
        notice("正在讀取專案…");
        fetch(
                () ->
                        connection.read(
                                WorkspaceApi.PLUGIN
                                        + "conversation-projects?limit=60&offset="
                                        + offset),
                result -> {
                    JSONArray items = result.getJSONArray("items");
                    if (offset == 0) {
                        conversations.clear();
                        projects.clear();
                    }
                    JSONArray folders = result.optJSONArray("projects");
                    if (folders != null) {
                        for (int i = 0; i < folders.length(); i++)
                            rememberProject(folders.getJSONObject(i));
                    }
                    for (int i = 0; i < items.length(); i++)
                        rememberConversation(items.getJSONObject(i));
                    projectsLoaded = true;
                    loadFolds(result.optJSONObject("project_folds"));
                    next = result.optInt("next_offset", -1);
                    if (next <= offset) next = -1;
                    notice("");
                    if (page == Page.HOME || page == Page.PROJECT) renderProjects();
                    if (onComplete != null) onComplete.run();
                },
                () -> loadProjects(offset, onComplete));
    }

    private static String conversationSummary(JSONObject entry) {
        String hint = str(entry, "task_hint", "");
        String summary = str(entry, "summary", "");
        if (hint.isEmpty()) return summary.isEmpty() ? "尚無摘要" : summary;
        return summary.isEmpty() ? hint : hint + " · " + summary;
    }

    private static String str(JSONObject o, String k, String fallback) {
        if (o == null || o.isNull(k)) return fallback;
        String s = o.optString(k, "").trim();
        return s.isEmpty() ? fallback : s;
    }

    private Project projectOf(JSONObject row) {
        String group = row.isNull("group") ? null : row.optString("group", null);
        return group == null ? UNFILED : new Project(group, str(row, "project", "未命名專案"), str(row, "category", ""));
    }

    private void rememberProject(JSONObject row) {
        Project folder = projectOf(row);
        if (folder.group != null) projects.put(folder.group, folder);
    }

    private void rememberConversation(JSONObject row) throws Exception {
        String id = row.getString("id");
        conversations.put(str(row, "key", id), row);
    }

    private Iterable<Project> projectList() {
        LinkedHashMap<String, Project> folders = new LinkedHashMap<>(projects);
        for (JSONObject entry : conversations.values()) {
            Project folder = projectOf(entry);
            if (folder.group != null) folders.putIfAbsent(folder.group, folder);
        }
        return folders.values();
    }

    private void projectTools() {
        LinearLayout tools = row();
        tools.setPadding(dp(16), dp(6), dp(16), dp(6));
        categoryButton = button("", this::chooseCategory);
        categoryButton.setSingleLine(true);
        categoryButton.setEllipsize(TextUtils.TruncateAt.END);
        categoryButton.setBackgroundResource(R.drawable.category_button);
        categoryButton.setCompoundDrawablesRelativeWithIntrinsicBounds(
                0, 0, R.drawable.category_arrow, 0);
        categoryButton.setCompoundDrawablePadding(dp(4));
        categoryButton.setPadding(dp(10), 0, dp(8), 0);
        tools.addView(categoryButton, new LinearLayout.LayoutParams(0, -2, 4));
        SearchView search = new SearchView(app);
        search.setIconifiedByDefault(false);
        search.setQueryHint("搜尋專案");
        search.setMaxWidth(Integer.MAX_VALUE);
        search.setQuery(projectQuery, false);
        search.setMinimumHeight(dp(48));
        search.setOnQueryTextListener(
                new SearchView.OnQueryTextListener() {
                    @Override public boolean onQueryTextSubmit(String query) {
                        search.clearFocus();
                        return true;
                    }

                    @Override public boolean onQueryTextChange(String query) {
                        if (!active || page != Page.HOME || query.equals(projectQuery)) return false;
                        projectQuery = query;
                        renderProjects();
                        scroll.scrollTo(0, 0);
                        return true;
                    }
                });
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(0, -2, 6);
        size.setMarginStart(dp(6));
        tools.addView(search, size);
        layout.addView(tools);
    }

    private void chooseCategory() {
        ProjectDirectory directory = new ProjectDirectory(projectList(), categoryFilter, "");
        ArrayList<String> values = new ArrayList<>();
        values.add(null);
        values.addAll(directory.counts.keySet());
        String[] labels = new String[values.size()];
        for (int i = 0; i < values.size(); i++) {
            String key = values.get(i);
            int count = key == null ? directory.total : directory.counts.get(key);
            labels[i] = ProjectDirectory.title(key) + "  ·  " + count;
        }
        projectDialog =
                new AlertDialog.Builder(app)
                        .setTitle("篩選專案類別")
                        .setSingleChoiceItems(
                                labels, values.indexOf(directory.selected),
                                (dialog, index) -> {
                                    dialog.dismiss();
                                    categoryFilter = values.get(index);
                                    renderProjects();
                                    scroll.scrollTo(0, 0);
                                })
                        .setNegativeButton("取消", null)
                        .show();
    }

    private void projectSections() {
        ProjectDirectory directory = new ProjectDirectory(projectList(), categoryFilter, projectQuery,
                folds.collapsed);
        categoryFilter = directory.selected;
        String label = ProjectDirectory.title(categoryFilter);
        categoryButton.setText(label);
        categoryButton.setContentDescription("篩選專案類別，目前為" + label);
        categoryButton.setEnabled(!directory.counts.isEmpty());
        LinearLayout header = row();
        TextView title = text("專案", 23, true);
        header.addView(title);
        String total = directory.shown == directory.total
                ? String.valueOf(directory.total) : directory.shown + " / " + directory.total;
        TextView count = text(projectsLoaded ? total : "", 15, false);
        count.setPadding(dp(10), 0, 0, 0);
        count.setTextColor(color(R.color.entry_muted));
        header.addView(count, new LinearLayout.LayoutParams(0, -2, 1));
        Button bulk = button(directory.allCollapsed() ? "全部展開" : "全部收合", () -> {
            directory.toggleAll();
            saveFolds(directory);
            renderProjects();
        });
        if (!directory.filtered && directory.sections.size() > 1) header.addView(bulk);
        header.addView(button("新增專案", () -> askProjectName(null)));
        body.addView(header);
        directory.sections.forEach(
                (key, folders) -> {
                    LinearLayout section = row();
                    section.setMinimumHeight(dp(48));
                    section.setPadding(0, dp(8), dp(4), dp(8));
                    section.setFocusable(true);
                    if (android.os.Build.VERSION.SDK_INT >= 28) section.setAccessibilityHeading(true);
                    ImageView arrow = new ImageView(app);
                    arrow.setImageResource(R.drawable.category_arrow);
                    section.addView(arrow, new LinearLayout.LayoutParams(dp(16), dp(16)));
                    TextView name = text(ProjectDirectory.title(key), 15, true);
                    name.setPadding(dp(8), 0, dp(8), 0);
                    name.setTextColor(color(R.color.entry_green));
                    section.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
                    TextView amount = text(String.valueOf(folders.size()), 14, false);
                    amount.setTextColor(color(R.color.entry_muted));
                    section.addView(amount);
                    body.addView(section);
                    LinearLayout items = column();
                    for (Project folder : folders) folderItem(items, folder);
                    body.addView(items);
                    Runnable update = () -> {
                        boolean closed = directory.collapsed.contains(key);
                        arrow.setRotation(closed ? -90 : 0);
                        items.setVisibility(closed ? View.GONE : View.VISIBLE);
                        section.setContentDescription((closed ? "展開 " : "收合 ")
                                + ProjectDirectory.title(key) + "，" + folders.size() + " 個專案");
                    };
                    update.run();
                    section.setOnClickListener(v -> {
                        directory.toggle(key);
                        saveFolds(directory);
                        update.run();
                        bulk.setText(directory.allCollapsed() ? "全部展開" : "全部收合");
                    });
                });
        if (projectsLoaded && directory.shown == 0) {
            TextView empty = text(directory.total == 0 ? "還沒有專案。" : "沒有符合的專案。", 15, false);
            empty.setTextColor(color(R.color.entry_muted));
            empty.setPadding(0, dp(12), 0, dp(20));
            body.addView(empty);
        }
    }

    private void saveFolds(ProjectDirectory directory) {
        if (directory.filtered) return;
        folds.update(directory);
        persistFolds();
        if (sharedFolds) syncFolds();
    }

    private void persistFolds() {
        categoryFolds.edit()
                .putString(pairingId + ":workspace", foldWorkspace)
                .putStringSet(pairingId, folds.collapsed)
                .putLong(pairingId + ":revision", folds.revision)
                .putStringSet(pairingId + ":edits", folds.edits())
                .apply();
    }

    private void loadFolds(JSONObject value) {
        if (foldBusy) return;
        sharedFolds = value != null;
        main.removeCallbacks(foldPoll);
        if (!sharedFolds) return;
        try {
            acceptFolds(new WorkspaceApi.FoldState(value), null);
        } catch (IOException | org.json.JSONException malformed) {
            sharedFolds = false;
            android.util.Log.w("Wisp", "無效的專案收合偏好，保留本機設定");
        }
    }

    private void acceptFolds(WorkspaceApi.FoldState state, Folds.Change sent) {
        if (foldWorkspace != null && !foldWorkspace.equals(state.workspace)) {
            folds = new Folds(-1, Collections.emptySet(), Collections.emptySet());
            sent = null;
        }
        foldWorkspace = state.workspace;
        if (state.revision < folds.revision) {
            // A delayed catalogue response must not roll back the current view.
            if (sent != null) sharedFolds = false;
            else if (page == Page.HOME) main.postDelayed(foldPoll, 12000);
            return;
        }
        if (state.revision > folds.revision || sent != null) {
            folds.receive(state.revision, state.collapsed, sent, state.accepted);
            persistFolds();
        }
        if (page == Page.HOME) {
            if (folds.hasEdits()) syncFolds();
            else main.postDelayed(foldPoll, 12000);
        }
    }

    private void syncFolds() {
        if (!active || page != Page.HOME || !sharedFolds || foldBusy) return;
        main.removeCallbacks(foldPoll);
        foldBusy = true;
        WorkspaceApi connection = api;
        String workspace = foldWorkspace;
        Folds.Change sent = folds.next();
        foldWorker.execute(() -> {
            try {
                WorkspaceApi.FoldState state = connection.projectFolds(workspace, sent);
                main.post(() -> {
                    if (api != connection) return;
                    foldBusy = false;
                    Set<String> before = new HashSet<>(folds.collapsed);
                    acceptFolds(state, sent);
                    if (page == Page.HOME && categoryFilter == null && projectQuery.trim().isEmpty()
                            && !before.equals(folds.collapsed)) renderProjects();
                });
            } catch (Exception failure) {
                main.post(() -> {
                    if (api != connection) return;
                    foldBusy = false;
                    if (failure instanceof WorkspaceApi.Missing
                            || failure instanceof WorkspaceApi.SignedOut) sharedFolds = false;
                    else if (page == Page.HOME) main.postDelayed(foldPoll, 12000);
                });
            }
        });
    }

    private void renderProjects() {
        body.removeAllViews();
        if (page == Page.HOME) {
            projectSections();
        } else {
            LinearLayout header = row();
            header.addView(text("對話", 22, true), new LinearLayout.LayoutParams(0, dp(54), 1));
            header.addView(button("新增對話", () -> createChat(project)));
            body.addView(header);
            boolean hasConversations = false;
            for (JSONObject entry : conversations.values()) {
                if (!Objects.equals(project.group, projectOf(entry).group)) continue;
                hasConversations = true;
                item(
                        body,
                        chatTitle(entry),
                        conversationSummary(entry),
                        true,
                        () -> selectChat(entry, false));
            }
            if (projectsLoaded && !hasConversations) body.addView(text("這個專案還沒有對話。", 15, false));
        }
        if (next >= 0) {
            final int offset = next;
            Button older = button(page == Page.HOME ? "載入更多專案" : "載入更多對話", () -> {});
            older.setOnClickListener(
                    v -> {
                        older.setEnabled(false);
                        loadProjects(offset, null);
                    });
            body.addView(older);
        }
        if (page == Page.HOME) {
            heading(body, "其他");
            folderItem(body, UNFILED);
            item(
                    body,
                    "我的任務",
                    "任務卡與 Goal 文件",
                    () -> {
                        page = Page.CATALOGUE;
                        draw();
                    });
            item(
                    body,
                    "已封存對話",
                    "",
                    () -> {
                        page = Page.ARCHIVED;
                        draw();
                    });
        }
        JSONObject waiting = pendingChat();
        if (waiting != null) {
            body.addView(button("繼續建立對話", () -> completeCreation(waiting)));
            if (!waiting.isNull("session_id"))
                body.addView(button("開啟已建立的對話", () -> openCreatedChat(waiting)));
        }
    }

    private void folderItem(LinearLayout where, Project folder) {
        item(
                where,
                folder.name,
                "",
                true,
                () -> {
                    project = folder;
                    page = Page.PROJECT;
                    draw();
                });
    }

    private static String chatTitle(JSONObject row) {
        return str(row, "title", "未命名對話");
    }

    private void selectChat(JSONObject row, boolean archived) {
        String id = row.optString("id");
        if (!sid.equals(id)) draft = "";
        if (archived != archivedChat) draft = "";
        sid = id;
        archivedChat = archived;
        pendingChatRow = row.optBoolean("pending");
        title = chatTitle(row);
        project = projectOf(row);
        messageLimit = 60;
        page = Page.CHAT;
        draw();
    }

    private String focusedPath(String session) {
        return WorkspaceApi.PLUGIN + "conversation-projects?limit=1&focused=" + Uri.encode(session);
    }

    private void refreshConversation() {
        if (sid.isEmpty()) return;
        WorkspaceApi connection = api;
        final String session = sid;
        fetch(
                () -> connection.read(focusedPath(session)),
                result -> {
                    JSONObject row = result.optJSONObject("focused");
                    if (row != null) {
                        rememberConversation(row);
                        renderProjects();
                    }
                    notice("");
                },
                this::refreshConversation);
    }

    private void askProjectName(String session) {
        if (sending) return;
        if (session == null && pendingChat() != null) {
            resumeCreationNotice();
            return;
        }
        EditText field = new EditText(app);
        field.setSingleLine();
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        field.setHint("專案名稱");
        LinearLayout input = column();
        input.setPadding(dp(24), dp(8), dp(24), 0);
        input.addView(field);
        AlertDialog dialog =
                new AlertDialog.Builder(app)
                        .setTitle("新增專案")
                        .setMessage(session == null ? "建立專案及第一段空白對話。" : "將這段對話放入新專案。")
                        .setView(input)
                        .setNegativeButton("取消", null)
                        .setPositiveButton("建立", null)
                        .create();
        projectDialog = dialog;
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE)
                .setOnClickListener(
                        view -> {
                            String value = field.getText().toString();
                            String label = Normalizer.normalize(value, Normalizer.Form.NFC).trim();
                            if (label.isEmpty()
                                    || label.codePointCount(0, label.length()) > 80
                                    || value.contains("/")
                                    || value.contains("\\")
                                    || value.matches("(?s).*\\p{C}.*")) {
                                field.setError("請輸入 1 至 80 字的專案名稱，勿使用斜線或控制字元。");
                                return;
                            }
                            dialog.dismiss();
                            Project named = new Project(null, label);
                            if (session == null) beginCreation("named", named);
                            else assignConversation(session, "named", named);
                        });
    }

    private void chooseProject() {
        if (sending) return;
        String session = sid;
        ArrayList<String> names = new ArrayList<>();
        ArrayList<Runnable> choices = new ArrayList<>();
        for (Project choice : projectList()) {
            names.add(choice.name);
            choices.add(() -> assignConversation(session, "named", choice));
        }
        if (next >= 0) {
            names.add("載入更多專案");
            choices.add(() -> loadProjects(next, this::chooseProject));
        }
        names.add("新增專案");
        choices.add(() -> askProjectName(session));
        names.add("移到未分類");
        choices.add(() -> assignConversation(session, "unfiled", null));
        if (!pendingChatRow) {
            names.add("依工作區分類");
            choices.add(() -> assignConversation(session, "workspace", null));
        }
        projectDialog =
                new AlertDialog.Builder(app)
                        .setTitle("變更專案")
                        .setItems(
                                names.toArray(new String[0]),
                                (dialog, index) -> choices.get(index).run())
                        .setNegativeButton("取消", null)
                        .show();
    }

    private void assignConversation(String session, String mode, Project target) {
        if (sending || !sid.equals(session)) return;
        rememberDraft();
        WorkspaceApi connection = api;
        sending = true;
        notice("正在儲存專案…");
        boolean pending = pendingChatRow;
        worker.execute(
                () -> {
                    try {
                        JSONObject result =
                                connection.assign(
                                        session,
                                        mode,
                                        target == null ? null : target.name,
                                        target == null ? null : target.group,
                                        pending);
                        main.post(
                                () -> {
                                    sending = false;
                                    if (api != connection) return;
                                    try {
                                        rememberConversation(result);
                                        if (sid.equals(session)) {
                                            project = projectOf(result);
                                            pendingChatRow = result.optBoolean("pending");
                                        }
                                        if (page == Page.CHAT && sid.equals(session))
                                            notice("專案已更新。");
                                        if (page == Page.PROJECT || page == Page.HOME)
                                            renderProjects();
                                    } catch (Exception malformed) {
                                        notice("目前無法確認專案分類。請重新讀取。");
                                    }
                                });
                    } catch (Exception failure) {
                        main.post(
                                () -> {
                                    sending = false;
                                    if (api != connection
                                            || page != Page.CHAT
                                            || !sid.equals(session)) return;
                                    if (failure instanceof WorkspaceApi.SignedOut)
                                        error("登入已到期。", unlock);
                                    else notice("目前無法確認專案分類。可重新開啟「變更專案」再確認。");
                                });
                    }
                });
    }

    private JSONObject pendingChat() {
        String saved = operations.getString(PENDING_CHAT, null);
        if (saved == null) return null;
        try {
            return new JSONObject(saved);
        } catch (org.json.JSONException invalid) {
            return null;
        }
    }

    private void resumeCreationNotice() {
        notice("有一段尚待確認的新對話。請先繼續建立或開啟已建立的對話。");
    }

    private void createChat(Project folder) {
        if (pendingChat() != null) {
            resumeCreationNotice();
            return;
        }
        beginCreation(
                folder.group == null ? "unfiled" : "named", folder.group == null ? null : folder);
    }

    private void beginCreation(String mode, Project target) {
        if (sending || pendingChat() != null) return;
        try {
            String older = operations.getString("new", "");
            int separator = older.indexOf('|');
            String requestId =
                    separator < 0 ? UUID.randomUUID().toString() : older.substring(separator + 1);
            JSONObject requested =
                    new JSONObject()
                            .put("request_id", requestId)
                            .put("mode", mode)
                            .put("label", target == null ? null : target.name)
                            .put("group", target == null ? null : target.group);
            if (!operations
                    .edit()
                    .putString(PENDING_CHAT, requested.toString())
                    .remove("new")
                    .commit()) throw new IOException();
            completeCreation(requested);
        } catch (Exception failure) {
            notice("無法保留建立對話的紀錄。");
        }
    }

    private void completeCreation(JSONObject request) {
        if (sending) return;
        WorkspaceApi connection = api;
        int current = turn;
        sending = true;
        notice(request.isNull("session_id") ? "正在建立對話…" : "正在儲存專案…");
        worker.execute(
                () -> {
                    try {
                        JSONObject receipt = new JSONObject(request.toString());
                        String session = str(receipt, "session_id", null);
                        if (session == null) {
                            JSONObject created =
                                    connection.action(null, "", receipt.getString("request_id"));
                            session =
                                    str(
                                            created,
                                            "stored_session_id",
                                            created.optString("session_id"));
                            if (session.isEmpty()) throw new WorkspaceApi.UnknownSubmission();
                            receipt.put("session_id", session);
                            if (!operations
                                    .edit()
                                    .putString(PENDING_CHAT, receipt.toString())
                                    .commit()) throw new IOException();
                        }
                        JSONObject row =
                                connection.assign(
                                        session,
                                        receipt.getString("mode"),
                                        str(receipt, "label", null),
                                        receipt.optString("group", null),
                                        true);
                        finishCreation(connection, row, current);
                    } catch (Exception failure) {
                        main.post(
                                () -> {
                                    sending = false;
                                    if (api != connection
                                            || (page != Page.HOME && page != Page.PROJECT)) return;
                                    renderProjects();
                                    if (failure instanceof WorkspaceApi.SignedOut)
                                        error("登入已到期。", unlock);
                                    else if (pendingChat() != null
                                            && !pendingChat().isNull("session_id"))
                                        notice("對話已建立，專案分類尚未確認。你可以重試分類或開啟該對話。");
                                    else notice("建立結果尚未確認。繼續時會沿用同一次建立操作。");
                                });
                    }
                });
    }

    private void openCreatedChat(JSONObject request) {
        if (sending) return;
        WorkspaceApi connection = api;
        int current = turn;
        sending = true;
        notice("正在讀取已建立的對話…");
        worker.execute(
                () -> {
                    try {
                        String session = request.getString("session_id");
                        JSONObject result = connection.read(focusedPath(session));
                        JSONObject row = result.optJSONObject("focused");
                        // Hermes keeps an explicitly created empty conversation live until its
                        // first prompt.
                        if (row == null)
                            row = new JSONObject().put("id", session).put("pending", true);
                        finishCreation(connection, row, current);
                    } catch (Exception failure) {
                        main.post(
                                () -> {
                                    sending = false;
                                    if (api != connection || current != turn) return;
                                    if (failure instanceof WorkspaceApi.SignedOut)
                                        error("登入已到期。", unlock);
                                    else notice("目前無法開啟已建立的對話。請重試。");
                                });
                    }
                });
    }

    private void finishCreation(WorkspaceApi connection, JSONObject row, int current) {
        main.post(
                () -> {
                    sending = false;
                    try {
                        row.getString("id");
                        if (!operations.edit().remove(PENDING_CHAT).commit())
                            throw new IOException();
                        if (api != connection) return;
                        rememberConversation(row);
                        if (current == turn) {
                            selectChat(row, false);
                        } else if (page == Page.PROJECT || page == Page.HOME) {
                            renderProjects();
                            notice("對話已建立。");
                        }
                    } catch (Exception failure) {
                        if (api != connection) return;
                        if (page == Page.PROJECT || page == Page.HOME) renderProjects();
                        notice("無法讀取已建立的對話。請繼續原本的建立操作。");
                    }
                });
    }

    private static String content(Object value) {
        if (value instanceof String) return (String) value;
        if (value instanceof JSONArray) {
            ArrayList<String> parts = new ArrayList<>();
            JSONArray array = (JSONArray) value;
            for (int i = 0; i < array.length(); i++) {
                JSONObject part = array.optJSONObject(i);
                if (part != null && "text".equals(part.optString("type")))
                    parts.add(part.optString("text"));
            }
            return android.text.TextUtils.join("\n", parts);
        }
        return "";
    }

    private void openConversationCards() {
        rememberDraft();
        cardFromCatalogue = false;
        cardOffsets.clear();
        cardOffsets.add(0);
        page = Page.CARDS;
        draw();
    }

    private static final Pattern EMPHASIS =
            Pattern.compile("`([^`\\n]+)`|\\*\\*([^*\\n]+)\\*\\*");

    private static void inlineText(SpannableStringBuilder out, String line) {
        if (line.startsWith("    ") || line.startsWith("\t")) {
            out.append(line);
            return;
        }
        Matcher match = EMPHASIS.matcher(line);
        int offset = 0;
        while (match.find()) {
            out.append(line, offset, match.start());
            int start = out.length();
            boolean code = match.group(1) != null;
            out.append(match.group(code ? 1 : 2));
            out.setSpan(
                    code ? new TypefaceSpan("monospace") : new StyleSpan(Typeface.BOLD),
                    start, out.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            offset = match.end();
        }
        out.append(line, offset, line.length());
    }

    private void appendMessage(String msg, boolean assistant) {
        TextView paragraph = text("", 16, false);
        paragraph.setTextIsSelectable(true);
        paragraph.setLineSpacing(dp(2), 1.16f);
        paragraph.setPadding(0, 0, 0, dp(13));
        if (!assistant) {
            paragraph.setText(msg);
            body.addView(paragraph);
            return;
        }

        // One selectable text view per message, even for long lists. Never execute markup.
        SpannableStringBuilder out = new SpannableStringBuilder();
        boolean showCards = false;
        String previous = "";
        final int flags = Spanned.SPAN_EXCLUSIVE_EXCLUSIVE;
        for (ChatBlocks.Block block : ChatBlocks.parse(msg)) {
            String kind = block.kind;
            if ("card".equals(kind)) {
                showCards = true;
                continue;
            }
            if (out.length() > 0) {
                boolean adjacent = "bullet".equals(kind) && kind.equals(previous);
                out.append(adjacent || "heading".equals(previous) ? "\n" : "\n\n");
            }
            int start = out.length();
            if ("code".equals(kind)) {
                out.append(block.text);
                if (out.length() > start)
                    out.setSpan(new TypefaceSpan("monospace"), start, out.length(), flags);
            } else {
                if ("bullet".equals(kind)) out.append("•  ");
                if ("quote".equals(kind)) out.append("│ ");
                inlineText(out, block.text);
                if ("heading".equals(kind) && out.length() > start) {
                    out.setSpan(new StyleSpan(Typeface.BOLD), start, out.length(), flags);
                    out.setSpan(new RelativeSizeSpan(1.13f), start, out.length(), flags);
                }
                if ("quote".equals(kind))
                    out.setSpan(new ForegroundColorSpan(color(R.color.entry_muted)), start, out.length(), flags);
            }
            previous = kind;
        }
        if (out.length() > 0) {
            paragraph.setText(out);
            body.addView(paragraph);
        }
        if (showCards) body.addView(button("查看這段對話的任務卡", this::openConversationCards));
    }

    private void chat() {
        LinearLayout tools = row();
        tools.addView(button("查看任務卡", this::openConversationCards));
        tools.addView(
                button(
                        "更新對話",
                        () -> {
                            rememberDraft();
                            draw();
                        }));
        if (!archivedChat) tools.addView(button("變更專案", this::chooseProject));
        footer.addView(tools);
        transcript = null;
        messages();
        if (archivedChat) return;
        LinearLayout composer = row();
        editor = new EditText(app);
        editor.setHint("輸入訊息");
        editor.setText(draft);
        editor.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        editor.setMaxLines(4);
        composer.setPadding(dp(12), 0, dp(6), dp(6));
        composer.addView(editor, new LinearLayout.LayoutParams(0, -2, 1));
        composer.addView(
                button(
                        "送出",
                        () -> {
                            if (!sending && !editor.getText().toString().trim().isEmpty())
                                sendMessage();
                        }));
        footer.addView(composer);
    }

    private void messages() {
        WorkspaceApi connection = api;
        String path =
                "sessions/"
                        + Uri.encode(sid)
                        + "/messages?order=latest&inline_images=false&limit="
                        + messageLimit;
        boolean pending = pendingChatRow;
        fetch(
                () -> {
                    try {
                        return connection.read(path);
                    } catch (WorkspaceApi.Missing absent) {
                        if (!pending) throw absent;
                        return new JSONObject()
                                .put("messages", new JSONArray())
                                .put("pending", true);
                    }
                },
                j -> {
                    pendingChatRow = j.optBoolean("pending");
                    JSONArray rows = j.getJSONArray("messages");
                    String value = rows.toString();
                    if (!value.equals(transcript)) {
                        boolean atEnd = transcript == null || !scroll.canScrollVertically(1);
                        transcript = value;
                        body.removeAllViews();
                        if (rows.length() >= messageLimit && messageLimit < 500)
                            body.addView(
                                    button(
                                            "載入較早訊息",
                                            () -> {
                                                messageLimit = Math.min(500, messageLimit + 60);
                                                rememberDraft();
                                                draw();
                                            }));
                        for (int i = 0; i < rows.length(); i++) {
                            JSONObject m = rows.getJSONObject(i);
                            String role = m.optString("role");
                            if (!role.equals("user") && !role.equals("assistant")) continue;
                            String msg = content(m.opt("content"));
                            if (msg.isEmpty()) continue;
                            TextView who = text(role.equals("user") ? "你" : "Wisp", 13, true);
                            who.setTextColor(color(R.color.entry_green));
                            who.setPadding(0, dp(12), 0, dp(3));
                            body.addView(who);
                            appendMessage(msg, role.equals("assistant"));
                            line(body);
                        }
                        if (rows.length() == 0) body.addView(text("從第一則訊息開始。", 16, false));
                        if (atEnd) scroll.post(() -> scroll.fullScroll(View.FOCUS_DOWN));
                    }
                    if (!archivedChat) scheduleRefresh();
                },
                () -> {
                    rememberDraft();
                    draw();
                });
    }

    private final Runnable poll =
            () -> {
                if (active && page == Page.CHAT) messages();
            };

    private void scheduleRefresh() {
        main.removeCallbacks(poll);
        main.postDelayed(poll, 6000);
    }

    private void sendMessage() {
        if (sending) return;
        rememberDraft();
        String msg = draft.trim();
        String session = sid;
        // Retain the same operation ID for an explicit retry of the same unacknowledged input.
        String digest;
        try {
            digest =
                    android.util.Base64.encodeToString(
                            MessageDigest.getInstance("SHA-256")
                                    .digest(msg.getBytes(StandardCharsets.UTF_8)),
                            android.util.Base64.NO_WRAP);
        } catch (Exception unavailable) {
            return;
        }
        String saved = operations.getString(session, "");
        String id =
                saved.startsWith(digest + "|")
                        ? saved.substring(digest.length() + 1)
                        : UUID.randomUUID().toString();
        if (!operations.edit().putString(session, digest + "|" + id).commit()) {
            notice("無法保留送出紀錄。");
            return;
        }
        WorkspaceApi connection = api;
        int current = turn;
        sending = true;
        notice("正在送出…");
        worker.execute(
                () -> {
                    try {
                        JSONObject result = connection.action(session, msg, id);
                        String outcome = str(result, "status", "");
                        if (!java.util.Arrays.asList(
                                        "started", "queued", "accepted", "terminal", "ok")
                                .contains(outcome)) throw new WorkspaceApi.UnknownSubmission();
                        operations.edit().remove(session).commit();
                        main.post(
                                () -> {
                                    sending = false;
                                    if (sid.equals(session)) {
                                        if (editor != null
                                                && editor.getText().toString().trim().equals(msg))
                                            editor.setText("");
                                        if (draft.trim().equals(msg)) draft = "";
                                    }
                                    if (api != connection || current != turn) return;
                                    notice("queued".equals(outcome) ? "已排入這段對話。" : "已送達 4090。");
                                    main.removeCallbacks(poll);
                                    messages();
                                });
                    } catch (Exception failure) {
                        main.post(
                                () -> {
                                    sending = false;
                                    if (api != connection || current != turn) return;
                                    if (failure instanceof WorkspaceApi.SignedOut)
                                        error("登入已到期。", unlock);
                                    else
                                        notice(
                                                failure instanceof WorkspaceApi.UnknownSubmission
                                                        ? "送出結果尚未確認。請先更新對話，App 會保留這次送出的識別碼。"
                                                        : "連線未完成。請先更新對話，再決定是否重試。");
                                });
                    }
                });
    }

    private void archive(int offset) {
        if (offset == 0) archiveFolders.clear();
        WorkspaceApi connection = api;
        fetch(
                () ->
                        connection.read(
                                WorkspaceApi.PLUGIN
                                        + "conversation-projects?archived=true&limit=60&offset="
                                        + offset),
                result -> {
                    JSONArray entries = result.getJSONArray("items");
                    if (offset == 0 && entries.length() == 0)
                        body.addView(text("工作區還沒有已封存的對話。", 16, false));
                    for (int i = 0; i < entries.length(); i++) {
                        JSONObject entry = entries.getJSONObject(i);
                        Project folder = projectOf(entry);
                        LinearLayout group = archiveFolders.get(folder.group);
                        if (group == null) {
                            group = column();
                            archiveFolders.put(folder.group, group);
                            body.addView(group);
                            heading(group, folder.name);
                        }
                        item(
                                group,
                                chatTitle(entry),
                                conversationSummary(entry),
                                true,
                                () -> selectChat(entry, true));
                    }
                    int after = result.optInt("next_offset", -1);
                    if (after > offset) {
                        Button more = button("載入更多對話", () -> {});
                        more.setOnClickListener(
                                view -> {
                                    body.removeView(more);
                                    archive(after);
                                });
                        body.addView(more);
                    }
                },
                this::draw);
    }

    private void catalogue(int offset) {
        if (offset == 0) heading(body, "我的任務");
        WorkspaceApi connection = api;
        fetch(
                () ->
                        connection.read(
                                WorkspaceApi.PLUGIN + "task-catalogue?limit=40&offset=" + offset),
                result -> {
                    JSONArray items = result.getJSONArray("items");
                    if (offset == 0 && items.length() == 0)
                        body.addView(text("工作區還沒有任務卡。", 16, false));
                    for (int i = 0; i < items.length(); i++) {
                        cardItem(items.optJSONObject(i), true);
                    }
                    int after = result.optInt("next_offset", -1);
                    if (after >= 0) {
                        Button more = button("更多任務", () -> {});
                        more.setOnClickListener(
                                v -> {
                                    body.removeView(more);
                                    catalogue(after);
                                });
                        body.addView(more);
                    }
                },
                this::draw);
    }

    private static boolean validCardId(Object value) {
        if (!(value instanceof String)) return false;
        String id = (String) value;
        return !id.isEmpty() && id.equals(id.trim()) && !id.equals(".") && !id.equals("..");
    }

    private void cardItem(JSONObject task, boolean fromCatalogue) {
        if (task == null
                || !validCardId(task.opt("session_id"))
                || !validCardId(task.opt("objective_id"))) {
            body.addView(text("這張任務卡缺少原對話或任務識別資料，無法開啟。", 15, false));
            return;
        }
        String name =
                fromCatalogue
                        ? str(task, "title", str(task, "objective", "任務卡"))
                        : brief(str(task, "title", "任務卡"));
        int current = turn;
        item(
                body,
                name,
                fromCatalogue ? str(task, "summary", state(task)) : cardSummary(task),
                fromCatalogue,
                () -> {
                    if (current != turn) return;
                    cardFromCatalogue = fromCatalogue;
                    card = task;
                    cardTitle = name;
                    if (fromCatalogue) title = name;
                    page = Page.CARD;
                    draw();
                });
    }

    private static int nextCardOffset(JSONObject result, int offset) {
        Object cursor = result.opt("next_offset");
        if (cursor == JSONObject.NULL) return -1;
        if (!(cursor instanceof Integer || cursor instanceof Long)) throw new IllegalStateException();
        long nextOffset = ((Number) cursor).longValue();
        if (nextOffset <= offset || nextOffset > Integer.MAX_VALUE) throw new IllegalStateException();
        return (int) nextOffset;
    }

    private void cards() {
        heading(body, "這段對話的任務卡");
        int current = turn;
        int index = cardOffsets.size() - 1;
        int offset = cardOffsets.get(index);
        if (index > 0)
            body.addView(
                    button(
                            "較新的任務卡",
                            () -> {
                                if (current != turn) return;
                                cardOffsets.remove(index);
                                draw();
                            }));
        WorkspaceApi connection = api;
        String expectedSession = sid;
        String path =
                WorkspaceApi.PLUGIN
                        + "conversation-cards?session_id="
                        + Uri.encode(expectedSession)
                        + "&offset="
                        + offset
                        + "&limit=20";
        fetch(
                () -> connection.read(path),
                result -> {
                    if (!expectedSession.equals(sid)) return;
                    if (!expectedSession.equals(result.opt("session_id")))
                        throw new IllegalStateException();
                    JSONArray rows = result.getJSONArray("items");
                    int after = nextCardOffset(result, offset);
                    if (rows.length() == 0) {
                        if (after != -1) throw new IllegalStateException();
                        String empty = offset == 0 ? "這段對話還沒有任務卡。" : "沒有更早的任務卡。";
                        body.addView(text(empty, 16, false));
                        return;
                    }
                    body.addView(text("點選任務卡，查看最新檢查結果與 Goal 文件。", 15, false));
                    for (int i = 0; i < rows.length(); i++) cardItem(rows.optJSONObject(i), false);
                    if (after > offset)
                        body.addView(
                                button(
                                        "較早的任務卡",
                                        () -> {
                                            if (current != turn) return;
                                            cardOffsets.add(after);
                                            draw();
                                        }));
                },
                this::draw);
    }

    private static String brief(String value) {
        String line = value.replaceAll("\\s+", " ").trim();
        if (line.codePointCount(0, line.length()) <= 48) return line;
        return line.substring(0, line.offsetByCodePoints(0, 48)) + "…";
    }

    // Only show localized hints, never a raw workflow code or serialized object.
    private static String cardHint(JSONObject source, String key) {
        if (source == null || !(source.opt(key) instanceof String)) return "";
        String hint = source.optString(key).trim();
        return hint.matches("(?s).*[\u4e00-\u9fff].*") ? hint : "";
    }

    private static String cardStatus(JSONObject task) {
        String label = cardHint(task.optJSONObject("delivery"), "label");
        if (!label.isEmpty()) return brief(label);
        String integration =
                str(task, "integration_status", str(task.optJSONObject("integration"), "status", ""));
        return statusText(integration, statusText(task.optString("status"), "狀態待確認"));
    }

    private static String progress(JSONObject checks, String label) {
        if (checks == null) return "";
        int required = checks.optInt("required", -1);
        int passed = checks.optInt("passed", -1);
        if (required <= 0 || passed < 0 || passed > required) return "";
        return " · " + label + " " + passed + "/" + required;
    }

    private static String cardSummary(JSONObject task) {
        String summary = cardStatus(task);
        switch (task.optString("status")) {
            case "DRAFT":
            case "PROPOSED":
            case "WAITING_APPROVAL":
            case "PENDING":
            case "REJECTED":
                return summary;
            default:
                return summary
                        + progress(task.optJSONObject("tests"), "檢查通過")
                        + progress(task.optJSONObject("manual_acceptance"), "人工確認");
        }
    }

    private static String state(JSONObject task) {
        String label = str(task.optJSONObject("delivery"), "label", "");
        if (!label.isEmpty()) return label;
        String s = str(task.optJSONObject("integration"), "status", task.optString("status"));
        return statusText(s, s);
    }

    private static String statusText(String s, String fallback) {
        switch (s) {
            case "PENDING":
                return "待處理";
            case "APPROVED":
                return "已批准";
            case "COMPLETED":
                return "已完成";
            case "PASSED":
                return "已通過";
            case "DRAFT":
                return "草稿";
            case "PROPOSED":
            case "WAITING_APPROVAL":
                return "待批准";
            case "REVIEW":
                return "待檢閱";
            case "ACCEPTED":
                return "已接受";
            case "DOCUMENT_SAVED":
                return "文件已保存";
            case "APPLIED":
                return "已套回本機";
            case "VERIFYING":
                return "檢查中";
            case "WAITING_SCOPE_APPROVAL":
                return "等你確認工作範圍";
            case "WAITING_CHECKPOINT":
                return "等你檢閱這個階段";
            case "RECOVERY_REQUIRED":
                return "先核對檔案和備份";
            case "RUNNING":
                return "執行中";
            case "FAILED":
                return "未完成";
            case "REJECTED":
                return "已拒絕";
            case "ROLLED_BACK":
                return "已復原";
            case "TERMINATION_UNKNOWN":
                return "執行結果待確認";
            default:
                return fallback;
        }
    }

    private void originalGoal(String objective, String specObjective) {
        String content = objective.equals(cardTitle) ? "" : objective;
        if (!specObjective.isEmpty() && !specObjective.equals(objective)
                && !specObjective.equals(cardTitle)) {
            if (!content.isEmpty()) content += "\n\n規格目標\n";
            content += specObjective;
        }
        if (content.isEmpty()) return;
        TextView fullGoal = text(content, 16, false);
        fullGoal.setVisibility(View.GONE);
        Button toggle = button("查看原始目標", () -> {});
        toggle.setOnClickListener(
                v -> {
                    boolean expand = fullGoal.getVisibility() == View.GONE;
                    fullGoal.setVisibility(expand ? View.VISIBLE : View.GONE);
                    toggle.setText(expand ? "收合原始目標" : "查看原始目標");
                });
        body.addView(toggle);
        body.addView(fullGoal);
    }

    private void details() {
        int current = turn;
        WorkspaceApi connection = api;
        String session = card.optString("session_id");
        String objectiveId = card.optString("objective_id");
        String query =
                WorkspaceApi.PLUGIN
                        + "tasks/"
                        + Uri.encode(objectiveId)
                        + "?session_id="
                        + Uri.encode(session);
        fetch(
                () -> connection.read(query),
                task -> {
                    if (!session.equals(task.opt("session_id"))
                            || !objectiveId.equals(task.opt("objective_id")))
                        throw new IllegalStateException();
                    card = task;
                    heading(body, cardFromCatalogue ? str(task, "objective", "任務") : cardTitle);
                    body.addView(text(cardFromCatalogue ? state(task) : cardStatus(task), 16, true));
                    JSONObject delivery = task.optJSONObject("delivery");
                    String next =
                            cardFromCatalogue
                                    ? str(delivery, "next_step", "")
                                    : cardHint(delivery, "next_step");
                    if (!cardFromCatalogue && next.isEmpty()) next = cardHint(task, "next_step");
                    if (!next.isEmpty()) body.addView(text(next, 15, false));
                    JSONObject spec = task.optJSONObject("locked_spec");
                    if (spec == null) spec = task.optJSONObject("spec");
                    String objective = str(task, "objective", "");
                    String specObjective = str(spec, "objective", "");
                    if (!cardFromCatalogue) originalGoal(objective, specObjective);
                    else if (!specObjective.isEmpty() && !specObjective.equals(objective))
                        body.addView(text(specObjective, 16, false));
                    JSONObject checkpoint = task.optJSONObject("checkpoint");
                    if (checkpoint != null) {
                        String decision = str(checkpoint, "decision_prompt", "");
                        if (!decision.isEmpty()) {
                            heading(body, "待決定");
                            body.addView(text(decision, 16, false));
                        }
                    }
                    JSONArray criteria = spec == null ? null : spec.optJSONArray("acceptance");
                    if (criteria != null) {
                        boolean labeled = false;
                        for (int i = 0; i < criteria.length(); i++) {
                            JSONObject criterion = criteria.optJSONObject(i);
                            String expected = str(criterion, "expected", "");
                            if (expected.isEmpty()) continue;
                            if (!labeled) {
                                heading(body, "驗收條件");
                                labeled = true;
                            }
                            body.addView(text(expected, 16, false));
                        }
                    }
                    JSONArray files = task.optJSONArray("artifacts");
                    int visible = 0;
                    if (files != null)
                        for (int i = 0; i < files.length(); i++) {
                            JSONObject f = files.getJSONObject(i);
                            if (!f.optBoolean("available")
                                    || !f.optString("sha256").matches("[0-9a-f]{64}")
                                    || f.optInt("version", -1) != task.optInt("approval_version"))
                                continue;
                            if (!java.util.Arrays.asList("REVIEW", "ACCEPTED")
                                    .contains(task.optString("status"))) continue;
                            if (visible++ == 0) heading(body, "Goal 文件");
                            String label = f.optString("path");
                            JSONArray declared =
                                    spec == null ? null : spec.optJSONArray("artifacts");
                            if (declared != null)
                                for (int k = 0; k < declared.length(); k++) {
                                    JSONObject a = declared.optJSONObject(k);
                                    if (a != null && label.equals(a.optString("path"))) {
                                        label = str(a, "label", label);
                                        break;
                                    }
                                }
                            item(
                                    body,
                                    label,
                                    f.optString("path"),
                                    () -> {
                                        if (current != turn) return;
                                        document = f;
                                        page = Page.DOCUMENT;
                                        draw();
                                    });
                        }
                    if (visible == 0) body.addView(text("這張卡目前沒有可開啟的 Goal 文件。", 15, false));
                },
                this::draw);
    }

    private void loadDocument() {
        JSONObject f = document;
        WorkspaceApi connection = api;
        Uri.Builder q =
                new Uri.Builder()
                        .appendQueryParameter("session_id", card.optString("session_id"))
                        .appendQueryParameter("task_id", card.optString("objective_id"))
                        .appendQueryParameter("version", card.optString("approval_version"))
                        .appendQueryParameter("path", f.optString("path"))
                        .appendQueryParameter("sha256", f.optString("sha256"));
        heading(body, f.optString("path"));
        fetch(
                () ->
                        connection.read(
                                WorkspaceApi.PLUGIN + "artifacts?" + q.build().getEncodedQuery()),
                v -> {
                    if (!f.getString("path").equals(v.getString("path"))
                            || !f.getString("sha256").equals(v.getString("sha256"))
                            || v.getInt("version") != f.getInt("version")
                            || !f.getString("media_type").equals(v.getString("media_type")))
                        throw new IllegalStateException();
                    if ("utf-8".equals(v.optString("encoding"))) {
                        TextView file = text(v.getString("content"), 16, false);
                        if ("text/html".equals(v.optString("media_type")))
                            file.setText(
                                    android.text.Html.fromHtml(
                                            v.getString("content"),
                                            android.text.Html.FROM_HTML_MODE_COMPACT));
                        file.setTextIsSelectable(true);
                        body.addView(file);
                    } else if ("base64".equals(v.optString("encoding"))
                            && "image/png".equals(v.optString("media_type"))) {
                        byte[] png =
                                android.util.Base64.decode(
                                        v.getString("content"), android.util.Base64.DEFAULT);
                        android.graphics.BitmapFactory.Options options =
                                new android.graphics.BitmapFactory.Options();
                        options.inJustDecodeBounds = true;
                        android.graphics.BitmapFactory.decodeByteArray(png, 0, png.length, options);
                        if (options.outWidth < 1 || options.outHeight < 1)
                            throw new IllegalArgumentException();
                        options.inSampleSize = 1;
                        while (Math.max(options.outWidth, options.outHeight) / options.inSampleSize
                                > 1600) options.inSampleSize *= 2;
                        options.inJustDecodeBounds = false;
                        ImageView img = new ImageView(app);
                        img.setAdjustViewBounds(true);
                        img.setContentDescription(f.optString("path"));
                        img.setImageBitmap(
                                android.graphics.BitmapFactory.decodeByteArray(
                                        png, 0, png.length, options));
                        body.addView(img);
                    } else notice("此格式請用完整工作區查看。");
                },
                this::draw);
    }
}
