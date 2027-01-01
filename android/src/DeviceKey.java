package app.phonemic.companion;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;

import org.json.JSONObject;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.util.Base64;

/** Non-exportable signing key scoped to the paired PC address in this application. */
final class DeviceKey {
    private static String alias(Endpoint endpoint) throws Exception {
        byte[] hash=MessageDigest.getInstance("SHA-256").digest(endpoint.origin.getBytes(StandardCharsets.UTF_8));
        return "phonemic.desktop."+Base64.getUrlEncoder().withoutPadding().encodeToString(hash);
    }

    static synchronized JSONObject proof(Endpoint endpoint,byte[] binding,byte[] challenge) throws Exception {
        byte[] data=VideoWire.identityProof(binding,challenge);
        KeyStore store=KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        String id=alias(endpoint);
        if (!store.containsAlias(id)) {
            KeyPairGenerator generator=KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC,"AndroidKeyStore");
            generator.initialize(new KeyGenParameterSpec.Builder(id,KeyProperties.PURPOSE_SIGN)
                    .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                    .setDigests(KeyProperties.DIGEST_SHA256).build());
            generator.generateKeyPair();
        }
        Signature signature=Signature.getInstance("SHA256withECDSA");
        signature.initSign((PrivateKey)store.getKey(id,null));
        signature.update(data);
        Base64.Encoder b64=Base64.getEncoder();
        return new JSONObject().put("public",b64.encodeToString(store.getCertificate(id).getPublicKey().getEncoded()))
                .put("signature",b64.encodeToString(signature.sign()));
    }

    static synchronized void forget(Endpoint endpoint) throws Exception {
        KeyStore store=KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        store.deleteEntry(alias(endpoint));
    }
}
