package com.example;

import java.util.List;
import java.util.Map;

/** ダミーのサンプル。 */
public class LegacySync {
    private static final int MAX = 3;
    private int count, errors = 0;
    private Map<String, List<String>> cache;

    public int sync(List<String> ids, int mode, boolean dryRun) {
        int done = 0, skipped = 0;
        if (ids == null) return -1;
        outer:
        for (int i = 0; i < ids.size(); i++) {
            String id = ids.get(i);
            if (id.isEmpty()) {
                skipped++;
                continue;
            }
            switch (mode) {
                case 0:
                case 1:
                    count++;
                case 2:
                    done++;
                    break;
                case 3:
                    if (dryRun) {
                        break outer;
                    }
                    return done;
                default:
                    throw new IllegalArgumentException("mode: " + mode);
            }
            while (this.errors > MAX) {
                this.errors--;
            }
        }
        if (dryRun) {
            errors = 0;
        } else if (skipped > 0) {
            errors += skipped;
        } else {
            save(done);
        }
        ids.forEach(x -> {
            if (x.isEmpty()) return;
            cache.remove(x);
        });
        new Thread(new Runnable() {
            @Override
            public void run() {
                if (errors > 0) return;
                save(errors);
            }
        }).start();
        return done;
    }

    private void save(int n) {
        do {
            n--;
            if (n == 5) break;
        } while (n > 0);
        System.out.println(n > 0 ? "a" : "b");
    }
}
