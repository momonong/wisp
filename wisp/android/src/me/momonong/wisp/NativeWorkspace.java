package me.momonong.wisp;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.*;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Authenticated, native Android navigation. Only the optional full workspace uses a browser. */
final class NativeWorkspace {
    enum Page {
        HOME,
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
    private final List<JSONObject> conversations = new ArrayList<>();
    private final SharedPreferences operations;
    private WorkspaceApi api;
    private Page page = Page.HOME;
    private JSONObject card, document;
    private String sid = "", title = "", project, draft = "", transcript = "";
    private int turn, next = -1, messageLimit = 60;
    private boolean sending, active, cardFromCatalogue;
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
    }

    void open(String cookies) {
        api = new WorkspaceApi(cookies);
        active = true;
        draw();
    }

    void lock() {
        rememberDraft();
        active = false;
        turn++;
        main.removeCallbacksAndMessages(null);
        if (api != null) api.close();
        api = null;
        editor = null;
        screen.removeAllViews();
    }

    void destroy() {
        lock();
        worker.shutdownNow();
    }

    void rememberDraft() {
        if (editor != null) draft = editor.getText().toString();
    }

    boolean back() {
        if (!active || (page == Page.HOME && project == null)) return false;
        if (page == Page.DOCUMENT) page = Page.CARD;
        else if (page == Page.CARD) page = cardFromCatalogue ? Page.CATALOGUE : Page.CARDS;
        else if (page == Page.CATALOGUE) page = Page.HOME;
        else if (page == Page.CARDS) page = Page.CHAT;
        else if (page == Page.CHAT) {
            rememberDraft();
            page = Page.HOME;
        } else project = null;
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
        line(where);
        LinearLayout r = row();
        r.setPadding(dp(2), dp(10), dp(3), dp(10));
        r.setMinimumHeight(dp(60));
        View lamp = new View(app);
        lamp.setBackgroundColor(color(R.color.entry_green));
        r.addView(lamp, new LinearLayout.LayoutParams(dp(7), dp(7)));
        LinearLayout copy = column();
        copy.setPadding(dp(12), 0, dp(8), 0);
        copy.addView(text(label, 16, true));
        if (!detail.isEmpty()) {
            TextView hint = text(detail, 13, false);
            hint.setTextColor(color(R.color.entry_muted));
            copy.addView(hint);
        }
        r.addView(copy, new LinearLayout.LayoutParams(0, -2, 1));
        r.addView(text("›", 23, false));
        r.setFocusable(true);
        r.setOnClickListener(v -> click.run());
        where.addView(r);
    }

    private void monitor() {
        LinearLayout monitor = row();
        monitor.setBackgroundResource(R.drawable.monitor);
        monitor.setPadding(dp(19), dp(9), dp(14), dp(9));
        ImageView logo = new ImageView(app);
        logo.setImageResource(R.drawable.wisp_wordmark);
        logo.setContentDescription("Wisp");
        logo.setScaleType(ImageView.ScaleType.FIT_START);
        monitor.addView(logo, new LinearLayout.LayoutParams(dp(103), dp(33)));
        monitor.addView(new View(app), new LinearLayout.LayoutParams(0, 1, 1));
        ImageView mascot = new ImageView(app);
        mascot.setImageResource(R.drawable.wisp_icon);
        monitor.addView(mascot, new LinearLayout.LayoutParams(dp(65), dp(65)));
        body.addView(monitor, new LinearLayout.LayoutParams(-1, dp(90)));
    }

    private void draw() {
        turn++;
        main.removeCallbacksAndMessages(null);
        editor = null;
        layout = column();
        layout.setBackgroundColor(color(R.color.entry_paper));
        top = row();
        top.setPadding(dp(6), 0, dp(6), 0);
        layout.addView(top);
        if (page != Page.HOME || project != null) top.addView(button("返回", this::back));
        TextView barTitle =
                text(
                        page == Page.HOME ? "Wisp" : page == Page.CATALOGUE ? "我的任務" : title,
                        17,
                        true);
        barTitle.setSingleLine(true);
        barTitle.setEllipsize(android.text.TextUtils.TruncateAt.END);
        barTitle.setPadding(dp(8), 0, 0, 0);
        top.addView(barTitle, new LinearLayout.LayoutParams(0, -2, 1));
        top.addView(button("手機設定", settings));
        Button more = button("⋮", () -> {});
        more.setMinWidth(dp(44));
        more.setContentDescription("其他操作");
        more.setOnClickListener(
                v -> {
                    PopupMenu menu = new PopupMenu(app, more);
                    menu.getMenu().add("完整工作區");
                    menu.setOnMenuItemClickListener(
                            i -> {
                                rememberDraft();
                                full.run();
                                return true;
                            });
                    menu.show();
                });
        top.addView(more);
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
        if (page == Page.HOME) {
            renderHome();
            loadHome(0);
        } else if (page == Page.CATALOGUE) catalogue(0);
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
                                    else error("目前無法讀取 4090 的資料。", retry);
                                });
                    }
                });
    }

    private void error(String reason, Runnable retry) {
        notice(reason);
        footer.addView(button(retry == unlock ? "用指紋解鎖" : "重新讀取", retry));
    }

    private void loadHome(int offset) {
        WorkspaceApi connection = api;
        notice("正在讀取對話…");
        fetch(
                () ->
                        connection.read(
                                WorkspaceApi.PLUGIN
                                        + "conversation-projects?limit=60&offset="
                                        + offset),
                j -> {
                    JSONArray items = j.getJSONArray("items");
                    if (offset == 0) conversations.clear();
                    LinkedHashSet<String> seen = new LinkedHashSet<>();
                    for (JSONObject old : conversations) seen.add(old.getString("id"));
                    for (int i = 0; i < items.length(); i++) {
                        JSONObject entry = items.getJSONObject(i);
                        if (seen.add(entry.getString("id"))) conversations.add(entry);
                    }
                    next = j.optInt("next_offset", -1);
                    notice("");
                    renderHome();
                },
                this::draw);
    }

    private static String str(JSONObject o, String k, String fallback) {
        if (o == null || o.isNull(k)) return fallback;
        String s = o.optString(k, "").trim();
        return s.isEmpty() ? fallback : s;
    }

    private void renderHome() {
        body.removeAllViews();
        monitor();
        LinearLayout h = row();
        h.addView(text("我的工作區", 24, true), new LinearLayout.LayoutParams(0, dp(62), 1));
        h.addView(button("新增對話", this::createChat));
        body.addView(h);
        if (project == null)
            item(
                    body,
                    "我的任務",
                    "任務卡與 Goal 文件",
                    () -> {
                        page = Page.CATALOGUE;
                        draw();
                    });
        if (project == null && !conversations.isEmpty()) {
            heading(body, "專案");
            HorizontalScrollView strip = new HorizontalScrollView(app);
            strip.setHorizontalScrollBarEnabled(false);
            LinearLayout chips = row();
            LinkedHashSet<String> names = new LinkedHashSet<>();
            for (JSONObject c : conversations) names.add(str(c, "project", "未分類"));
            for (String name : names)
                chips.addView(
                        button(
                                name,
                                () -> {
                                    project = name;
                                    renderHome();
                                }));
            strip.addView(chips);
            body.addView(strip);
        }
        LinearLayout section = row();
        section.addView(
                text(project == null ? "最近對話" : project, 19, true),
                new LinearLayout.LayoutParams(0, dp(48), 1));
        if (project != null)
            section.addView(
                    button(
                            "所有專案",
                            () -> {
                                project = null;
                                renderHome();
                            }));
        body.addView(section);
        int count = 0;
        for (JSONObject c : conversations) {
            String group = str(c, "project", "未分類");
            if (project != null && !project.equals(group)) continue;
            count++;
            String id = str(c, "id", "");
            String name = str(c, "title", "未命名對話");
            item(body, name, group, () -> selectChat(id, name));
        }
        if (count == 0) body.addView(text("這裡還沒有對話。", 15, false));
        if (next >= 0) {
            int offset = next;
            Button older = button("更多對話", () -> {});
            older.setOnClickListener(
                    v -> {
                        older.setEnabled(false);
                        loadHome(offset);
                    });
            body.addView(older);
        }
    }

    private void selectChat(String id, String name) {
        if (!sid.equals(id)) draft = "";
        sid = id;
        title = name;
        messageLimit = 60;
        page = Page.CHAT;
        draw();
    }

    private void createChat() {
        if (!sending) mutate(true);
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

    private void chat() {
        LinearLayout tools = row();
        tools.addView(
                button(
                        "查看任務卡",
                        () -> {
                            rememberDraft();
                            cardFromCatalogue = false;
                            page = Page.CARDS;
                            draw();
                        }));
        tools.addView(
                button(
                        "更新對話",
                        () -> {
                            rememberDraft();
                            draw();
                        }));
        footer.addView(tools);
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
                                mutate(false);
                        }));
        footer.addView(composer);
        transcript = null;
        messages();
    }

    private void messages() {
        final WorkspaceApi connection = api;
        String key = Uri.encode(sid);
        fetch(
                () ->
                        connection.read(
                                "sessions/"
                                        + key
                                        + "/messages?order=latest&inline_images=false&limit="
                                        + messageLimit),
                j -> {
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
                            TextView paragraph = text(msg, 16, false);
                            paragraph.setTextIsSelectable(true);
                            paragraph.setPadding(0, 0, 0, dp(13));
                            body.addView(paragraph);
                            line(body);
                        }
                        if (rows.length() == 0) body.addView(text("從第一則訊息開始。", 16, false));
                        if (atEnd) scroll.post(() -> scroll.fullScroll(View.FOCUS_DOWN));
                    }
                    scheduleRefresh();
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

    private void mutate(boolean create) {
        if (sending) return;
        String msg = create ? "" : editor.getText().toString().trim();
        String owner = create ? "new" : sid;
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
        String saved = operations.getString(owner, "");
        String id =
                saved.startsWith(digest + "|")
                        ? saved.substring(digest.length() + 1)
                        : UUID.randomUUID().toString();
        if (!operations.edit().putString(owner, digest + "|" + id).commit()) {
            notice("無法保留送出紀錄。");
            return;
        }
        WorkspaceApi connection = api;
        int current = turn;
        String session = sid;
        sending = true;
        notice(create ? "正在建立對話…" : "正在送出…");
        worker.execute(
                () -> {
                    try {
                        JSONObject result = connection.action(create ? null : session, msg, id);
                        String outcome = str(result, "status", "");
                        if (!create
                                && !java.util.Arrays.asList(
                                                "started", "queued", "accepted", "terminal", "ok")
                                        .contains(outcome))
                            throw new WorkspaceApi.UnknownSubmission();
                        String created =
                                create
                                        ? str(
                                                result,
                                                "stored_session_id",
                                                result.getString("session_id"))
                                        : "";
                        operations.edit().remove(owner).commit();
                        main.post(
                                () -> {
                                    sending = false;
                                    if (!active || current != turn) return;
                                    if (create) {
                                        selectChat(created, "新對話");
                                        return;
                                    }
                                    if (editor.getText().toString().trim().equals(msg)) {
                                        editor.setText("");
                                        draft = "";
                                    }
                                    notice("queued".equals(outcome) ? "已排入這段對話。" : "已送達 4090。");
                                    main.removeCallbacks(poll);
                                    messages();
                                });
                    } catch (Exception failure) {
                        main.post(
                                () -> {
                                    sending = false;
                                    if (!active || current != turn) return;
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
                        JSONObject task = items.getJSONObject(i);
                        String name = str(task, "objective", "任務卡");
                        item(
                                body,
                                name,
                                state(task),
                                () -> {
                                    cardFromCatalogue = true;
                                    card = task;
                                    title = name;
                                    page = Page.CARD;
                                    draw();
                                });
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

    private String cardSession() {
        return cardFromCatalogue ? card.optString("session_id") : sid;
    }

    private void cards() {
        heading(body, "任務卡");
        WorkspaceApi connection = api;
        String key = Uri.encode(sid);
        fetch(
                () -> connection.read(WorkspaceApi.PLUGIN + "tasks?session_id=" + key),
                result -> {
                    JSONArray rows = result.getJSONArray("tasks");
                    if (rows.length() == 0) body.addView(text("這段對話還沒有任務卡。", 16, false));
                    for (int i = 0; i < rows.length(); i++) {
                        JSONObject task = rows.getJSONObject(i);
                        item(
                                body,
                                str(task, "objective", "任務"),
                                state(task),
                                () -> {
                                    card = task;
                                    page = Page.CARD;
                                    draw();
                                });
                    }
                },
                this::draw);
    }

    private static String state(JSONObject task) {
        String s = str(task.optJSONObject("integration"), "status", task.optString("status"));
        switch (s) {
            case "DRAFT":
                return "草稿";
            case "PROPOSED":
            case "WAITING_APPROVAL":
                return "待批准";
            case "REVIEW":
                return "待檢閱";
            case "ACCEPTED":
                return "已接受";
            case "APPLIED":
                return "已套用";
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
                return s;
        }
    }

    private void details() {
        WorkspaceApi connection = api;
        String query =
                WorkspaceApi.PLUGIN
                        + "tasks/"
                        + Uri.encode(card.optString("objective_id"))
                        + "?session_id="
                        + Uri.encode(cardSession());
        fetch(
                () -> connection.read(query),
                task -> {
                    card = task;
                    heading(body, str(task, "objective", "任務"));
                    body.addView(text(state(task), 16, true));
                    JSONObject spec = task.optJSONObject("locked_spec");
                    if (spec == null) spec = task.optJSONObject("spec");
                    if (spec != null) {
                        String objective = str(spec, "objective", "");
                        if (!objective.isEmpty() && !objective.equals(task.optString("objective")))
                            body.addView(text(objective, 16, false));
                    }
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
                        .appendQueryParameter("session_id", cardSession())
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
