package com.example.hc;

public class Legacy extends Activity {
    private static final String TAG = "Legacy"; // 変数・定数
    public static final int MAX = 500;
    private static final int[] SIZES = {16, 32};
    private int retry = 3; // expect: named/value
    private int[] steps = {2, 4}; // expect: magic/value magic/value

    @Test(timeout = 5000)
    void show(int n, String s) {
        textView.setText("合計 " + n); // expect: ui/ui
        textView.setTextSize(14); // expect: magic/arg
        Toast.makeText(this, "Saved", 1).show(); // expect: ui/ui
        new AlertDialog.Builder(this).setTitle("題名").setNegativeButton("戻る", null); // expect: ui/ui ui/ui
        Log.e(TAG, "error"); // expect: string/log
        if ("admin".equals(s)) return; // expect: string/compare
        switch (n) {
            case 7: // expect: magic/compare
                n = 8; // expect: named/value
                break;
            default:
                n += 9; // expect: magic/calc
        }
        String m = "メッセージ"; // 変数・定数
        for (int i = 0; i < 10; i++) { } // expect: magic/compare
        throw new IllegalStateException("状態が不正"); // expect: string/exception
    }

    @Override
    public int hashCode() { return 31 * retry; }
}
