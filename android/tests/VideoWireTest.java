package app.phonemic.companion;

import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.util.Base64;
import javax.crypto.AEADBadTagException;

public final class VideoWireTest {
    public static void main(String[] args) throws Exception {
        byte[] key = new byte[32];
        for (int i=0; i<key.length; i++) key[i]=(byte)i;
        // Two synthetic records from native_video.pack_record with the test key above.
        byte[] data = Base64.getDecoder().decode("UE1WMQAAAEgAAAAAAAAAAQMiI24lDKQLYZP0Lyw6VKwN2dOQsSoZhKtHVRTDxrrFgW+khQxQydWfvbUYtKpCqAaiRzjX2lbBgefUrcnepzkDcXMATVurX1BNVjEAAAAvAAAAAAAAAAI58OoHoRuFFwM3MA3x3L37gI2wYCwtYZEzMOMABKansGpCJRVnxkg5JpJdhsnGWA==");
        DataInputStream src = new DataInputStream(new ByteArrayInputStream(data));
        VideoWire read = new VideoWire(key);
        VideoWire.Packet p = read.next(src);
        if (!p.metadata.contains("h264") || p.length() <= 9 || p.config()[0][4] != 103) {
            throw new AssertionError("Annex B record");
        }
        if (read.next(src).length()!=0 || src.available()!=0) throw new AssertionError("counter");
        try {
            read.next(new DataInputStream(new ByteArrayInputStream(data)));
            throw new AssertionError("late duplicate");
        } catch(java.io.IOException expected) { }
        data[data.length-1]^=1;
        read = new VideoWire(key);
        src = new DataInputStream(new ByteArrayInputStream(data));
        read.next(src);
        try {
            read.next(src);
            throw new AssertionError("damaged packet");
        } catch(AEADBadTagException expected) { }
        if (VideoWire.identityProof(new byte[48],new byte[32]).length !=
                "PhoneMic-AI/desktop/v1".length()+81) throw new AssertionError("identity bytes");
        System.out.println("Paired video stream interoperability OK");
    }
}
