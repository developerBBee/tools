package com.example.app.ui.settings;

import android.os.Bundle;
import androidx.appcompat.app.AppCompatActivity;
import com.example.app.R;

/**
 * 設定画面。
 */
public class SettingsActivity extends AppCompatActivity implements android.view.View.OnClickListener {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_settings);
        // ライセンス画面を開く（クラスの中なので拾わない）
        new LoadingDialog(this).show();
    }

    @Override
    public void onClick(android.view.View v) {}
}
