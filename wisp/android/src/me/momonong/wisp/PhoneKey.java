package me.momonong.wisp;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;

final class PhoneKey {
    private static final String ALIAS = "wisp-phone-v1";
    private final KeyStore keys;
    final String publicKey;
    final String id;

    PhoneKey() throws Exception {
        keys = KeyStore.getInstance("AndroidKeyStore");
        keys.load(null);
        if (!keys.containsAlias(ALIAS)) {
            KeyPairGenerator generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore");
            generator.initialize(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                    .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                    .setDigests(KeyProperties.DIGEST_SHA256).setUserAuthenticationRequired(true)
                    .setInvalidatedByBiometricEnrollment(true).build());
            generator.generateKeyPair();
        }
        byte[] encoded = keys.getCertificate(ALIAS).getPublicKey().getEncoded();
        publicKey = base64(encoded);
        StringBuilder hex = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(encoded))
            hex.append(String.format(java.util.Locale.ROOT, "%02x", b & 255));
        id = hex.toString();
    }

    Signature signer() throws Exception {
        Signature signer = Signature.getInstance("SHA256withECDSA");
        signer.initSign((java.security.PrivateKey) keys.getKey(ALIAS, null));
        return signer;
    }

    String sign(Signature signature, String nonce) throws Exception {
        if (!nonce.matches("[a-zA-Z0-9_-]{43}")) throw new IllegalArgumentException();
        signature.update(("Wisp Android login v1\nhttps://momonong.me/wisp/\nmorris\n" + id + "\n" + nonce)
                .getBytes(StandardCharsets.US_ASCII));
        return base64(signature.sign());
    }

    static void reset() throws Exception {
        KeyStore keys = KeyStore.getInstance("AndroidKeyStore");
        keys.load(null);
        keys.deleteEntry(ALIAS);
    }

    private static String base64(byte[] bytes) {
        return Base64.encodeToString(bytes, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING);
    }
}
