package com.example.nn;

class JavaCaller {
    void run(JavaTarget t, String s) {
        new FromJava("a", s);
        new FromJava("a", null);
        t.plain("x");
        t.fromVariable(s);
        t.setProp("p");
        t.setNulled(null);
        Integer n = t.getBoxed();
    }
    void literal(String s) { }
}
