package com.example.app;

import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;

public class ItemAdapter {
    View create(ViewGroup parent) {
        /* R.dimen.unused_dimen in a block comment */
        return LayoutInflater.from(parent.getContext()).inflate(R.layout.item_row, parent, false);
    }
}
