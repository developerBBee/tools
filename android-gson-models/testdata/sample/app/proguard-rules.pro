-keepattributes Signature
-keep class com.example.gm.Kept { *; }
-keepclassmembers class * extends com.example.gm.KeptBase { <fields>; }
# 名前は残さないルール・フィールドを残さないルール
-keep,allowobfuscation class com.example.gm.KeptNoName { *; }
-keep class com.example.gm.KeptClassOnly
