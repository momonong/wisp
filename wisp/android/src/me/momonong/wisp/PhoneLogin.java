package me.momonong.wisp;

import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import javax.net.ssl.HttpsURLConnection;

final class PhoneLogin {
    static final String ORIGIN = "https://momonong.me";
    static final String EDGE_COOKIE = "__Secure-wisp_phone";

    static JSONObject begin(PhoneKey key) throws Exception {
        JSONObject answer = post("/wisp-phone/begin", new JSONObject().put("public",key.publicKey), null, null);
        if (!key.id.equals(answer.getString("device"))) throw new IOException("裝置資料不符。");
        return answer;
    }

    static List<String> login(String nonce, String signed) throws Exception {
        JSONObject verified = post("/wisp-phone/prove",new JSONObject().put("challenge",nonce)
                .put("signature",signed),null,null);
        String edge = verified.getString("edge");
        String grant = verified.getString("login");
        if (!edge.matches("[A-Za-z0-9_-]{43}") || !grant.matches("[A-Za-z0-9_-]{43}"))
            throw new IOException("登入回覆無效。");
        List<String> cookies = new ArrayList<>();
        JSONObject loggedIn = post("/wisp/auth/password-login", new JSONObject().put("provider","wisp-phone")
                .put("username","morris").put("password",grant).put("next","/"), EDGE_COOKIE+"="+edge, cookies);
        if (!loggedIn.optBoolean("ok") || cookies.isEmpty()) throw new IOException("工作區登入未完成。");
        cookies.add(EDGE_COOKIE+"="+edge+"; Secure; HttpOnly; SameSite=Strict; Path=/wisp/");
        return cookies;
    }

    private static JSONObject post(String path, JSONObject body, String cookie, List<String> resultCookies) throws Exception {
        HttpsURLConnection connection = (HttpsURLConnection) new URL(ORIGIN + path).openConnection();
        try {
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(10000);
            connection.setReadTimeout(15000);
            connection.setRequestMethod("POST");
            connection.setRequestProperty("Content-Type","application/json");
            connection.setRequestProperty("Origin", ORIGIN);
            if (cookie != null) connection.setRequestProperty("Cookie", cookie);
            connection.setDoOutput(true);
            byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
            connection.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream out = connection.getOutputStream()) { out.write(bytes); }
            if (connection.getResponseCode() != 200) throw new IOException("手機登入服務沒有接受這次請求。");
            if (resultCookies != null) {
                for (Map.Entry<String,List<String>> header : connection.getHeaderFields().entrySet()) {
                    if (!"Set-Cookie".equalsIgnoreCase(header.getKey())) continue;
                    for (String value : header.getValue()) {
                        String attributes = value.toLowerCase(java.util.Locale.ROOT);
                        if (!attributes.contains("; secure") || !attributes.contains("; httponly")
                                || attributes.contains("; domain=")) throw new IOException("工作區 Cookie 設定不符。");
                        resultCookies.add(value);
                    }
                }
            }
            try (InputStream in = connection.getInputStream(); ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[1024];
                int length;
                while ((length = in.read(buffer)) != -1) {
                    if (out.size() + length > 8192) throw new IOException("回覆過大。");
                    out.write(buffer, 0, length);
                }
                return new JSONObject(out.toString("UTF-8"));
            }
        } finally { connection.disconnect(); }
    }
}
