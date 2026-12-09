package com.example.shop.data.db;

import android.content.Context;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import static com.example.shop.data.db.ShopContract.*;

public class ShopDbHelper extends SQLiteOpenHelper {
    private static final int VERSION = 3;

    public ShopDbHelper(Context context) {
        super(context, "shop.db", null, VERSION);
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE " + TABLE_CUSTOMERS + " ("
                + COL_ID + " INTEGER PRIMARY KEY, "
                + "name TEXT NOT NULL, "
                + "email TEXT UNIQUE)");
        db.execSQL("CREATE TABLE IF NOT EXISTS " + TABLE_ORDERS + " ("
                + COL_ID + " INTEGER PRIMARY KEY AUTOINCREMENT, "
                + "customer_id INTEGER, "
                + "ordered_at TEXT)");
        db.execSQL(SQL_CREATE_ORDER_ITEMS);
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        if (oldVersion < 3) {
            db.execSQL("ALTER TABLE " + TABLE_ORDERS + " ADD COLUMN status TEXT");
        }
    }
}
