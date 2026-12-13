package com.example.app.settings;

public class SettingsViewModel {
    private String theme = "light";

    public static SettingsViewModel create() {
        return new SettingsViewModel();
    }

    public String getTheme() {
        return theme;
    }

    public void setTheme(String theme) {
        this.theme = theme;
    }
}
