# -keep class com.example.ref.OnlyTag
-dontwarn com.example.ref.NotModel
-keepattributes Signature
-keepclassmembers class * extends android.view.View { void set*(***); }
-keep class com.example.ref.kept.Kept* { *; }
-keepnames class com.example.ref.kept.Listed
-keep,allowobfuscation public class com.example.ref.kept.Holder$Nested {
    <fields>;
}
