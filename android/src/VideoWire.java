package app.phonemic.companion;

import java.io.DataInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** One authenticated stream per grant. The ticket and key only live in memory. */
final class VideoWire {
    private static final int MAGIC = 0x504d5631; // PMV1
    private final SecretKeySpec key;
    private long expected = 1;

    VideoWire(byte[] secret) {
        if (secret.length != 32) throw new IllegalArgumentException();
        key = new SecretKeySpec(secret, "AES");
    }

    static byte[] identityProof(byte[] binding, byte[] challenge) {
        if (binding.length != 48 || challenge.length != 32) throw new IllegalArgumentException();
        byte[] domain = "PhoneMic-AI/desktop/v1".getBytes(StandardCharsets.US_ASCII);
        return ByteBuffer.allocate(domain.length+81).put(domain).put((byte)0)
                .put(binding).put(challenge).array();
    }

    Packet next(DataInputStream input) throws IOException, GeneralSecurityException {
        byte[] aad = new byte[16];
        input.readFully(aad);
        ByteBuffer header=ByteBuffer.wrap(aad);
        int marker=header.getInt(), size=header.getInt();
        long seq=header.getLong();
        if (marker != MAGIC || size < 22 || size > 12*1024*1024 || seq != expected)
            throw new IOException("Invalid video header");
        byte[] data = new byte[size];
        input.readFully(data);
        byte[] iv=ByteBuffer.allocate(12).putInt(MAGIC).putLong(seq).array();
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE,key,new GCMParameterSpec(128,iv));
        cipher.updateAAD(aad);
        byte[] plain=cipher.doFinal(data);
        int n=ByteBuffer.wrap(plain).getInt();
        if (n<2 || n>8192 || n+4>plain.length) throw new IOException("Invalid metadata");
        expected++;
        return new Packet(new String(plain,4,n,StandardCharsets.UTF_8),plain,n+4);
    }

    static final class Packet {
        final String metadata;
        final byte[] data;
        final int offset;
        Packet(String metadata,byte[] data,int offset) {
            this.metadata=metadata;
            this.data=data;
            this.offset=offset;
        }
        int length() { return data.length-offset; }

        /** Return H.264 parameter sets in the four-byte prefix form expected by MediaCodec. */
        byte[][] config() throws IOException {
            byte[][] params=new byte[2][];
            int start=-1;
            for (int i=offset; i<=data.length; i++) {
                if (i==data.length || (i+3<=data.length && data[i]==0 && data[i+1]==0 && data[i+2]==1)) {
                    if (start>=0 && start<i) {
                        int type=data[start]&31;
                        if (type==7 || type==8) {
                            int end=i;
                            if (end<data.length && data[end-1]==0) end--;
                            if (end-start>65536 || end<=start) throw new IOException("Invalid parameter set");
                            byte[] csd=new byte[4+end-start];
                            csd[3]=1;
                            System.arraycopy(data,start,csd,4,end-start);
                            params[type-7]=csd;
                            if (params[0]!=null && params[1]!=null) return params;
                        }
                    }
                    start=i+3;
                    i+=2;
                }
            }
            throw new IOException("Missing AVC configuration");
        }
    }
}
