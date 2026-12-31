package me.momonong.wisp;

import android.net.Uri;

import org.java_websocket.client.WebSocketClient;
import org.java_websocket.drafts.Draft_6455;
import org.java_websocket.handshake.ServerHandshake;
import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;

import javax.net.ssl.HttpsURLConnection;

/** Uses the same authenticated REST and session RPC contracts as the desktop client. */
final class WorkspaceApi {
    static final String PLUGIN = "plugins/wisp-core/";
    private final String cookies;
    private volatile Rpc socket;
    private volatile boolean closed;

    static final class SignedOut extends IOException {}

    static final class Missing extends IOException {}

    static final class UnknownSubmission extends IOException {}

    WorkspaceApi(String cookies) {
        this.cookies = cookies;
    }

    void close() {
        closed = true;
        Rpc old = socket;
        if (old != null) old.close();
    }

    JSONObject read(String path) throws Exception {
        return request(path, "GET", null);
    }

    static final class FoldState {
        final String workspace;
        final long revision;
        final Set<String> collapsed = new HashSet<>();
        final Set<String> accepted = new HashSet<>();

        FoldState(JSONObject data) throws IOException, org.json.JSONException {
            workspace = data.getString("workspace");
            if (!workspace.matches("[0-9a-f]{32}")) throw new IOException("無效的工作區識別碼");
            Object version = data.opt("revision");
            if (!(version instanceof Integer || version instanceof Long))
                throw new IOException("無效的專案偏好版本");
            revision = ((Number) version).longValue();
            if (revision < 0) throw new IOException("無效的專案偏好版本");
            JSONArray values = data.getJSONArray("collapsed");
            for (int i = 0; i < values.length(); i++) {
                Object key = values.get(i);
                if (!(key instanceof String)) throw new IOException("無效的專案類別");
                collapsed.add((String) key);
            }
        }
    }

    FoldState projectFolds(String workspace, ProjectDirectory.Folds.Change batch) throws Exception {
        String path = PLUGIN + "project-folds";
        if (batch == null) return new FoldState(read(path));
        JSONObject body = new JSONObject()
                .put("workspace", workspace)
                .put("revision", batch.revision)
                .put("changes", new JSONObject(batch.changes));
        if (batch.initialize) body.put("initialize", true);
        JSONObject response = request(path, "PUT", body);
        FoldState state = new FoldState(response);
        JSONArray accepted = response.getJSONArray("accepted");
        for (int i = 0; i < accepted.length(); i++) state.accepted.add(accepted.getString(i));
        return state;
    }

    JSONObject assign(String session, String mode, String label, String group, boolean pending)
            throws Exception {
        JSONObject body =
                new JSONObject().put("session_id", session).put("mode", mode).put("select", true);
        if (label != null) body.put("label", label);
        if (group != null) body.put("group", group);
        if (pending) body.put("pending", true);
        return request(PLUGIN + "conversation-projects", "PUT", body);
    }

    private JSONObject request(String path, String method, JSONObject body) throws Exception {
        if (closed) throw new IOException();
        HttpsURLConnection conn =
                (HttpsURLConnection)
                        new URL(PhoneLogin.ORIGIN + "/wisp/api/" + path).openConnection();
        try {
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setConnectTimeout(8000);
            conn.setReadTimeout(15000);
            conn.setRequestProperty("Origin", PhoneLogin.ORIGIN);
            conn.setRequestProperty("Cookie", cookies);
            conn.setRequestProperty("Accept", "application/json");
            conn.setRequestMethod(method);
            if (!"GET".equals(method)) {
                byte[] payload =
                        body == null
                                ? new byte[0]
                                : body.toString().getBytes(StandardCharsets.UTF_8);
                if (body != null) conn.setRequestProperty("Content-Type", "application/json");
                conn.setFixedLengthStreamingMode(payload.length);
                conn.setDoOutput(true);
                try (java.io.OutputStream out = conn.getOutputStream()) {
                    out.write(payload);
                }
            }
            int status = conn.getResponseCode();
            if (status == 401 || status == 403) throw new SignedOut();
            if (status == 404) throw new Missing();
            if (status != 200) throw new IOException("工作區回傳 " + status);
            try (InputStream in = conn.getInputStream();
                    ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] bytes = new byte[8192];
                int n;
                while ((n = in.read(bytes)) != -1) {
                    if (out.size() + n > 6 * 1024 * 1024) throw new IOException("資料超過單頁大小");
                    out.write(bytes, 0, n);
                }
                return new JSONObject(out.toString("UTF-8"));
            }
        } finally {
            conn.disconnect();
        }
    }

    // A socket is opened only for a user action. Incoming events are reflected by the
    // transcript read; losing the socket never repeats a prompt.
    JSONObject action(String session, String message, String operationId) throws Exception {
        String ticket = request("auth/ws-ticket", "POST", null).getString("ticket");
        Map<String, String> headers = new HashMap<>();
        headers.put("Cookie", cookies);
        headers.put("Origin", PhoneLogin.ORIGIN);
        URI uri =
                URI.create(
                        "wss"
                                + PhoneLogin.ORIGIN.substring(5)
                                + "/wisp/api/ws?ticket="
                                + Uri.encode(ticket));
        Rpc rpc = new Rpc(uri, headers);
        socket = rpc;
        try {
            if (closed || !rpc.connectBlocking(10, TimeUnit.SECONDS))
                throw new IOException("無法連到對話");
            if (closed) throw new IOException();
            if (session == null) {
                return rpc.call(
                        1, "session.create", new JSONObject().put("request_id", operationId), true);
            }
            JSONObject attached =
                    rpc.call(
                            1,
                            "session.resume",
                            new JSONObject().put("session_id", session).put("omit_messages", true),
                            false);
            String live = attached.getString("session_id");
            if (closed) throw new IOException();
            return rpc.call(
                    2,
                    "prompt.submit",
                    new JSONObject()
                            .put("session_id", live)
                            .put("text", message)
                            .put("submission_id", operationId),
                    true);
        } finally {
            rpc.close();
            socket = null;
        }
    }

    private static final class Rpc extends WebSocketClient {
        final ArrayBlockingQueue<JSONObject> replies = new ArrayBlockingQueue<>(4);
        static final JSONObject DISCONNECTED = new JSONObject();

        Rpc(URI uri, Map<String, String> headers) {
            super(uri, new Draft_6455(), headers, 8000);
        }

        @Override
        public void onOpen(ServerHandshake h) {}

        @Override
        public void onClose(int n, String reason, boolean remote) {
            replies.offer(DISCONNECTED);
        }

        @Override
        public void onError(Exception error) {
            replies.offer(DISCONNECTED);
        }

        @Override
        public void onMessage(String frame) {
            try {
                JSONObject data = new JSONObject(frame);
                if (data.has("id") && (data.has("result") || data.has("error")))
                    replies.offer(data);
            } catch (org.json.JSONException invalid) {
                replies.offer(DISCONNECTED);
            }
        }

        JSONObject call(int id, String method, JSONObject params, boolean mutation)
                throws Exception {
            String frame =
                    new JSONObject()
                            .put("jsonrpc", "2.0")
                            .put("id", id)
                            .put("method", method)
                            .put("params", params)
                            .toString();
            send(frame);
            JSONObject reply = replies.poll(20, TimeUnit.SECONDS);
            if (reply == null || reply == DISCONNECTED || reply.optInt("id", -1) != id) {
                if (mutation) throw new UnknownSubmission();
                throw new IOException("對話連線已中斷");
            }
            if (reply.has("error")) throw new IOException("工作區未接受這個操作");
            return reply.getJSONObject("result");
        }
    }
}
