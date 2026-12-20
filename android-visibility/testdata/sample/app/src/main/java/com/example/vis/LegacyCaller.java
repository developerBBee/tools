package com.example.vis;

public class LegacyCaller {
    // Members.calledFromJava() と UtilsKt.getTopProp() を Java から呼ぶ
    int call(Members m) {
        return m.calledFromJava() + UtilsKt.getTopProp(); // m.neverUsed() はコメントなので数えない
    }
}
