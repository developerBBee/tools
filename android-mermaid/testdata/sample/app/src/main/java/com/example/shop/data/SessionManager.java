package com.example.shop.data;

public class SessionManager {
    private static SessionManager instance;
    private String token;

    private SessionManager() { }

    public static synchronized SessionManager getInstance() {
        if (instance == null) {
            instance = new SessionManager();
        }
        return instance;
    }

    public String getToken() { return token; }
}
