package app.phonemic.companion;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

final class QrFrame {
    static String read(byte[] luma, int width, int height) {
        try {
            PlanarYUVLuminanceSource y = new PlanarYUVLuminanceSource(
                luma, width, height, 0, 0, width, height, false);
            return new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(y))).getText();
        } catch (ReaderException | RuntimeException ignored) {
            return null;
        }
    }
}
