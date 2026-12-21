package com.example.log;

import android.content.Context;
import java.util.List;
import java.util.concurrent.Callable;

public class LegacyHelper extends Object implements Runnable {
    private static final String TAG = "Legacy";
    private final Context context;
    private Runnable task = () -> {
        System.out.println("lambda");
    };

    static {
        System.loadLibrary("x");
    }

    {
        System.out.println("instance init");
    }

    public LegacyHelper(Context context) {
        super();
        this.context = context;
    }

    LegacyHelper() {
        this(null);
    }

    @Override
    public void run() {
        System.out.println("run");
    }

    @SuppressWarnings("unchecked")
    private <T> List<T> cast(Object o) throws ClassCastException {
        return (List<T>) o;
    }

    public int[] numbers() { return new int[] {1, 2}; }

    void empty() {}

    protected Callable<String> callable() {
        return new Callable<String>() {
            @Override
            public String call() {
                return "c";
            }
        };
    }

    @Override
    public String toString() {
        return "LegacyHelper";
    }

    static class Nested {
        void nested() {
            if (true) {
                System.out.println("n");
            }
        }
    }

    interface Listener {
        void onEvent(String name);

        default void onOther() {
            System.out.println("other");
        }
    }

    enum Mode {
        ON {
            @Override
            String label() { return "on"; }
        },
        OFF("off");

        Mode() {
        }

        Mode(String s) {
        }

        String label() {
            return name();
        }
    }
}
