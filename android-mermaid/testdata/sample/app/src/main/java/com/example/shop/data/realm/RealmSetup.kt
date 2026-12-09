package com.example.shop.data.realm

import io.realm.annotations.RealmModule

@RealmModule(classes = [User::class, Address::class, Post::class, Comment::class])
class AppRealmModule
