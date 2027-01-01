package app.phonemic.companion;

public final class EndpointTest {
    private static void check(String value, boolean expected) {
        Endpoint endpoint = Endpoint.parse(value);
        if ((endpoint != null) != expected) throw new AssertionError(value);
        if (expected && !Endpoint.parse(endpoint.url).url.equals(endpoint.url)) throw new AssertionError("roundtrip");
    }
    public static void main(String[] args) {
        String key = "/12345678901234567890123456789012/#k=1234567890123456789012345678901234567890123&a=xchacha20,xsalsa20";
        check("192.168.0.2:8254", true);
        check("http://10.200.0.2:8565/", true);
        check("http://172.16.0.1:8010" + key, true);
        check("http://100.127.0.2:5555", true);
        check("https://test-host.trycloudflare.com" + key, true);
        String[] invalid = {"", null, "http://10.3.4.6:", "10.2.3.4:65536", "127.0.0.1:80",
            "http://192.168.000.2:81", "http://10.0.0.1:8080/foo", "http://10.0.0.1:8080/?redirect=1",
            "https://test-host.trycloudflare.com/", "https://test-host.trycloudflare.com.evil.org" + key,
            "http://10.0.0.1@evil.com:80", "http://evil.com@10.0.0.1:80", "javascript:alert(1)",
            "10.0.2.4:1234/#k=123", "100.128.0.1:8080", "172.32.0.1:80", "192.168.0.256:80"};
        for (String value : invalid) check(value, false);
        System.out.println("Endpoint policy passed");
    }
}
