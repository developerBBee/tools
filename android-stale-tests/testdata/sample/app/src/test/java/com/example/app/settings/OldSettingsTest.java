package com.example.app.settings;

import static org.junit.Assert.assertEquals;

import android.support.test.runner.AndroidJUnit4;
import com.example.app.settings.LegacyPrefs;
import org.junit.Test;
import org.junit.runner.RunWith;

@RunWith(AndroidJUnit4.class)
public class OldSettingsTest {
    @Test
    public void language() {
        SettingsViewModel vm = new SettingsViewModel();
        assertEquals("ja", vm.getLanguage());
        assertEquals(1, LegacyPrefs.VERSION);
    }
}
