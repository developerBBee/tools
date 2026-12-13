package com.example.app.settings;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

public class SettingsViewModelTest {
    @Test
    public void changesTheme() {
        SettingsViewModel vm = SettingsViewModel.create();
        vm.setTheme("dark");
        assertEquals("dark", vm.getTheme());
    }
}
