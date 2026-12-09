package com.example.app.ui.settings;

import android.app.Dialog;
import android.content.Context;
import com.example.app.R;

// 読み込み中ダイアログ
class LoadingDialog extends Dialog {
    LoadingDialog(Context context) {
        super(context);
        setContentView(R.layout.dialog_loading);
    }
}
