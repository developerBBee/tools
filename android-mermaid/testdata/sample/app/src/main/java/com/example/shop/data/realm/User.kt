package com.example.shop.data.realm

import io.realm.RealmList
import io.realm.RealmObject
import io.realm.RealmResults
import io.realm.annotations.Ignore
import io.realm.annotations.Index
import io.realm.annotations.LinkingObjects
import io.realm.annotations.PrimaryKey
import io.realm.annotations.RealmClass
import io.realm.annotations.Required

// Realm Java SDK を Kotlin から使う書き方
open class User : RealmObject() {
    @PrimaryKey
    var id: Long = 0

    @Index
    @Required
    var name: String = ""

    var address: Address? = null

    var favorites: RealmList<Post> = RealmList()

    @LinkingObjects("author")
    val authoredPosts: RealmResults<Post>? = null

    @Ignore
    var temp: String = ""
}

@RealmClass(embedded = true)
open class Address : RealmObject() {
    var city: String = ""
    var zip: String? = null
}

open class Post : RealmObject() {
    @PrimaryKey
    var id: String = ""
    var author: User? = null
    var tags: RealmList<String> = RealmList()
}
