package com.example.vv.reassigned;

// setter のメソッド参照と、( の前に空白がある呼び出し
public class ReassignedCaller {
    void call(JavaRef r, JavaSpace s) {
        java.util.function.Consumer<Integer> c = r::setByRef;
        s.setSpaced (1);
    }
}
