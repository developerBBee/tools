package com.example.app;

import java.io.IOException;
import java.util.*;

/**
 * 古い Java のクラス。public void fake() { if (a) b; }
 */
public class LegacyManager extends Base implements Runnable, // expect-class: LegacyManager functions=9
        Comparable<LegacyManager> {
    private static final Map<String, Integer> CACHE = new HashMap<>();
    private final Runnable task = new Runnable() {
        @Override
        public void run() { // expect: run class=LegacyManager cc=1 lines=2
        }
    };
    private int[] values = {1, 2, 3};
    private int limit = compute(3);

    static { // expect: static {} class=LegacyManager cc=1
        CACHE.put("a", 1);
    }

    public LegacyManager(int a) { // expect: LegacyManager class=LegacyManager params=1
        this(a, "x");
    }

    LegacyManager(int a, String b) { // expect: LegacyManager class=LegacyManager params=2
        super(b);
    }

    @SuppressWarnings("unchecked")
    public static <T extends Comparable<? super T>> List<T> sort(List<? extends T> in, boolean desc) // expect: sort class=LegacyManager cc=6 nest=1 params=2 lines=10
            throws IOException, IllegalStateException {
        List<T> out = new ArrayList<>(in);
        if (desc && !out.isEmpty()) {
            Collections.sort(out, (a, b) -> b.compareTo(a));
        } else if (out.size() > 1 || in == null) {
            Collections.sort(out);
        }
        return out.isEmpty() ? null : out;
    }

    String label(int code) { // expect: label class=LegacyManager cc=5 nest=1 params=1 lines=10
        switch (code) {
            case 1:
            case 2:
                return "low";
            case 3: return "mid";
            default:
                return code > 10 ? "high" : "unknown";
        }
    }

    @Override
    public void run() { // expect: run class=LegacyManager cc=3 nest=3 params=0 lines=11
        for (int i = 0; i < values.length; i++) {
            synchronized (this) {
                try {
                    process(i);
                } catch (Exception e) {
                    e.printStackTrace();
                }
            }
        }
    }

    char brace() { return '{'; } // expect: brace class=LegacyManager cc=1 lines=1

    int[] array() { return new int[] {1}; } // expect: array class=LegacyManager nest=1

    abstract void todo();

    static class Holder { // expect-class: LegacyManager.Holder functions=1
        private Holder() { } // expect: Holder class=LegacyManager.Holder params=0
    }

    enum Color { // expect-class: LegacyManager.Color functions=3
        RED("r") {
            @Override String code() { return "R"; } // expect: code class=LegacyManager.Color
        },
        GREEN("g");

        private final String c;

        Color(String c) { this.c = c; } // expect: Color class=LegacyManager.Color params=1

        String code() { return c; } // expect: code class=LegacyManager.Color
    }
}

interface Listener { // expect-class: Listener functions=1
    void onEvent(String e);

    default void onError(Throwable t) { // expect: onError class=Listener cc=2 nest=1
        if (t != null) { t.printStackTrace(); }
    }
}
