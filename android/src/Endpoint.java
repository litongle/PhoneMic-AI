package app.phonemic.companion;

import java.net.URI;
import java.util.regex.Pattern;

/** Only accept addresses emitted by PhoneMic. Scanned data is never opened by another app. */
final class Endpoint {
    private static final Pattern IPV4 = Pattern.compile("(?:0|[1-9][0-9]{0,2})(?:[.](?:0|[1-9][0-9]{0,2})){3}");
    private static final Pattern KEY = Pattern.compile("k=[A-Za-z0-9_-]{43}&a=[A-Za-z0-9_,.-]{1,120}");
    final String url, origin, path, label;

    private Endpoint(URI u) {
        label = u.getRawAuthority();
        origin = u.getScheme() + "://" + label;
        path = u.getRawPath().isEmpty() ? "/" : u.getRawPath();
        url = origin + path + (u.getRawFragment() == null ? "" : "#" + u.getRawFragment());
    }

    static Endpoint parse(String value) {
        if (value == null || value.length() > 512) return null;
        String input = value.trim();
        if (!input.contains("://")) input = "http://" + input;
        try {
            URI uri = URI.create(input);
            if (uri.getRawUserInfo() != null || uri.getRawQuery() != null || uri.getHost() == null) return null;
            int port = uri.getPort();
            if (!uri.getRawAuthority().equals(uri.getHost() + (port == -1 ? "" : ":" + port))) return null;
            String path = uri.getRawPath();
            String key = uri.getRawFragment();
            boolean withKey = path.matches("/[A-Za-z0-9_-]{32}/") && key != null && KEY.matcher(key).matches();
            boolean manual = (path.isEmpty() || path.equals("/")) && key == null;
            if ("https".equals(uri.getScheme())) {
                if (!withKey || (port != -1 && port != 443)
                        || !uri.getHost().matches("[a-z0-9-]{1,63}[.]trycloudflare[.]com")) return null;
            } else if (!"http".equals(uri.getScheme()) || (!withKey && !manual)
                    || port < 1 || port > 65535 || !localIPv4(uri.getHost())) return null;
            return new Endpoint(uri);
        } catch (IllegalArgumentException ex) {
            return null;
        }
    }

    boolean allowsNative() {
        String host=URI.create(origin).getHost();
        return origin.startsWith("http://") && localIPv4(host) && !host.startsWith("100.");
    }

    private static boolean localIPv4(String host) {
        if (!IPV4.matcher(host).matches()) return false;
        String[] parts = host.split("[.]");
        int a = Integer.parseInt(parts[0]), b = Integer.parseInt(parts[1]);
        for (String octet : parts) if (Integer.parseInt(octet) > 255) return false;
        return a == 10 || (a == 172 && b >= 16 && b <= 31) || (a == 192 && b == 168)
            || (a == 100 && b >= 64 && b <= 127);
    }
}
