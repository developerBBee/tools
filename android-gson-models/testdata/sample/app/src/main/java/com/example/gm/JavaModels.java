package com.example.gm;

import com.google.gson.Gson;
import com.google.gson.annotations.SerializedName;
import com.google.gson.reflect.TypeToken;
import java.lang.reflect.Type;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

public class JavaModels {
    public static class JUser { // expect: confirmed r noname
        private String name = "x";
        @SerializedName("items") private Map<String, List<JItem>> items, more;
        private static JStatic shared;
        private transient JTransient skipped;
        public String getName() { return name; }
    }
    public static class JItem { @SerializedName("id") int id; } // expect: confirmed r
    public static class JStatic { int id; }
    public static class JTransient { int id; }
    public static class JNoDefault { // expect: confirmed r default
        @SerializedName("n") private int n = 7;
        public JNoDefault(int n) { this.n = n; }
    }
    public class JInner { @SerializedName("id") int id; } // expect: confirmed r shape
    public static class JToken { @SerializedName("id") int id; } // expect: confirmed r
    public static class JArray { @SerializedName("id") int id; } // expect: confirmed r
    public static class JWritten { @SerializedName("id") int id; } // expect: confirmed w
    public static class JLoop { @SerializedName("id") int id; } // expect: confirmed w
    public static class JWrapped { @SerializedName("id") int id; } // expect: confirmed r
    public static class JField { @SerializedName("id") int id; } // expect: confirmed r
    public static class JSuper { @SerializedName("id") int id; } // expect: confirmed r
    public static class JFromKotlinUtil { @SerializedName("id") int id; } // expect: confirmed r
    public static class JNone { int id; }

    static class Loader<T> {
        private final Class<T> clazz;
        Loader(Class<T> clazz) { this.clazz = clazz; }
        T load(String json) { return new Gson().fromJson(json, clazz); }
    }

    static class SuperLoader extends Loader<JSuper> {
        SuperLoader() { super(JSuper.class); }
    }

    private static final Gson GSON = new Gson();

    public static <T> T parse(String json, Class<T> clazz) {
        return GSON.fromJson(json, clazz);
    }

    void run(String json, List<JLoop> loops) {
        JUser user = GSON.fromJson(json, JUser.class);
        GSON.fromJson(json, JNoDefault.class);
        GSON.fromJson(json, JInner.class);
        Type type = new TypeToken<ArrayList<JToken>>() {}.getType();
        List<JToken> tokens = GSON.fromJson(json, type);
        JArray[] array = GSON.fromJson(json, JArray[].class);
        final JWritten written = new JWritten();
        GSON.toJson(written);
        for (JLoop loop : loops) {
            GSON.toJson(loop);
        }
        parse(json, JWrapped.class);
        new Loader<>(JField.class).load(json);
        JsonUtil.INSTANCE.parse(json, JFromKotlinUtil.class);
        System.out.println(JNone.class.getSimpleName() + user + tokens + array.length);
    }
}
