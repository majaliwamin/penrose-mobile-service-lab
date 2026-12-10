package com.genymobile.scrcpy;

import org.junit.Test;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

public class PenroseSessionPolicyTest {

    @Test
    public void defaultsToVideoOnlyAndViewOnly() {
        Options options = new Options();
        assertTrue(options.getVideo());
        assertFalse(options.getAudio());
        assertFalse(options.getControl());
    }

    @Test
    public void penrosePolicyDisablesAudioEvenIfRequestedByHost() {
        Options options = Options.parse(BuildConfig.VERSION_NAME, "audio=true", "control=true");
        options.applyPenroseSessionPolicy();
        assertFalse(options.getAudio());
        // Control remains available only when the host explicitly opted in.
        assertTrue(options.getControl());
    }
}
