package com.example.vv;

// Java から Kotlin のプロパティの setter を呼ぶ（javaSet と isEnabled は再代入あり）
public class LegacyCaller {
    public void call(Properties p) {
        p.setJavaSet(1);
        p.setEnabled(true);
        // p.setPublicNever("comment は数えない");
        String s = "p.setTopPublic(\"文字列も数えない\")";
    }
}
