package com.example.core.model

import io.realm.kotlin.ext.realmListOf
import io.realm.kotlin.types.EmbeddedRealmObject
import io.realm.kotlin.types.RealmList
import io.realm.kotlin.types.RealmObject
import io.realm.kotlin.types.RealmResults
import io.realm.kotlin.types.annotations.PersistedName
import io.realm.kotlin.types.annotations.PrimaryKey
import io.realm.kotlin.ext.backlinks
import org.mongodb.kbson.ObjectId

// Realm Kotlin SDK の書き方
class Product : RealmObject {
    @PrimaryKey
    var _id: ObjectId = ObjectId()
    var name: String = ""
    @PersistedName("price_yen")
    var price: Int = 0
    var category: Category? = null
    var reviews: RealmList<Review> = realmListOf()
}

class Category : RealmObject {
    @PrimaryKey
    var code: String = ""
    val products: RealmResults<Product> by backlinks(Product::category)
}

class Review : EmbeddedRealmObject {
    var stars: Int = 0
    var text: String? = null
}
