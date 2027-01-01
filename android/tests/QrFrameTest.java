package app.phonemic.companion;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.qrcode.QRCodeWriter;
import java.util.Arrays;

public final class QrFrameTest {
    public static void main(String[] args) throws Exception {
        String address = "https://example-lan-pairing.trycloudflare.com/"
            + "12345678901234567890123456789012/#k=1234567890123456789012345678901234567890123&a=xchacha20,xsalsa20";
        BitMatrix code = new QRCodeWriter().encode(address, BarcodeFormat.QR_CODE, 480, 480);
        byte[] frame = new byte[1280 * 720];
        Arrays.fill(frame, (byte) 220);
        if (QrFrame.read(frame, 1280, 720) != null) throw new AssertionError("empty");
        for (int x = 0; x < 480; ++x)
            for (int y = 0; y < 480; ++y)
                if (code.get(x,y)) frame[(120+x) * 1280 + 879-y] = 30;
        if (!address.equals(QrFrame.read(frame, 1280, 720))) throw new AssertionError("rotated QR");
        System.out.println("QR frame decoding passed");
    }
}
