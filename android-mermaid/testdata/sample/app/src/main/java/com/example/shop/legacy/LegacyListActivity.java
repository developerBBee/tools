package com.example.shop.legacy;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import com.example.shop.ui.DetailActivity;

/**
 * 古い一覧画面（Shift_JIS で保存されたファイル）
 */
public class LegacyListActivity extends Activity {
    private static final String ACTION_WEB = "com.example.shop.action.OPEN_WEB";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        // 詳細画面へ
        startActivity(new Intent(this, DetailActivity.class));
    }

    void openWeb() {
        // 暗黙的 Intent
        startActivity(new Intent(ACTION_WEB));
    }
}
