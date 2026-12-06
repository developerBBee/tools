package com.example.shop.data.realm;

import io.realm.RealmObject;
import io.realm.annotations.PrimaryKey;

public class Comment extends RealmObject {
    @PrimaryKey
    private String id;
    private String body;
    private Post post;
    private transient int cached;

    public String getId() { return id; }
}
