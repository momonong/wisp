package me.momonong.wisp;

import java.net.URI;
import java.net.URISyntaxException;

final class GatewayAddress {
    static final String PREFS = "wisp";
    static final String URL_KEY = "gateway_url";
    static final String DEFAULT = "https://momonong.me/wisp/";

    private GatewayAddress() {}

    static String httpsUrl(String input) {
        try {
            URI url = new URI(input.trim());
            if (!"https".equalsIgnoreCase(url.getScheme()) || url.getHost() == null
                    || url.getRawUserInfo() != null || url.getRawQuery() != null
                    || url.getRawFragment() != null || url.getPort() == 0 || url.getPort() > 65535) {
                throw new IllegalArgumentException("Invalid gateway address");
            }
            String normalized = "https" + url.normalize().toASCIIString().substring(url.getScheme().length());
            return url.getRawPath().isEmpty() ? normalized + "/" : normalized;
        } catch (URISyntaxException error) {
            throw new IllegalArgumentException("Invalid gateway address", error);
        }
    }
}
