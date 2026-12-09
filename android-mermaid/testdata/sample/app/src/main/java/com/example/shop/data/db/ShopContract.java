package com.example.shop.data.db;

public final class ShopContract {
    public static final String TABLE_CUSTOMERS = "customers";
    public static final String TABLE_ORDERS = "orders";
    public static final String TABLE_ORDER_ITEMS = "order_items";
    public static final String COL_ID = "_id";

    public static final String SQL_CREATE_ORDER_ITEMS =
            "CREATE TABLE " + TABLE_ORDER_ITEMS + " ("
            + COL_ID + " INTEGER PRIMARY KEY AUTOINCREMENT, "
            + "order_id INTEGER NOT NULL REFERENCES " + TABLE_ORDERS + "(" + COL_ID + "), "
            + "product_code TEXT, "
            + "quantity INTEGER DEFAULT 1)";

    private ShopContract() { }
}
