package com.example.app.ui

import androidx.compose.runtime.Composable

// @Composable 関数は、ネストと引数の数を Compose 用の閾値（既定: 6 / 8）で判定する

// 引数 7・ネスト 6: 通常の閾値（5 / 4）は超えるが、Compose 用の閾値は超えない
@Preview(name = "login", showBackground = true)
@Composable
private fun LoginForm( // expect: LoginForm compose=1 nest=6 params=7
    email: String,
    password: String,
    onEmailChange: (String) -> Unit,
    onPasswordChange: (String) -> Unit,
    onLogin: () -> Unit,
    onForgot: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Surface(modifier) {
        Column {
            Row {
                Box {
                    Button(onClick = {
                        if (email.isNotEmpty()) {
                            onLogin()
                        }
                    }) { Text("login") }
                }
            }
        }
    }
}

// ネスト 7: Compose 用の閾値（6）も超える
@androidx.compose.runtime.Composable
internal fun DeepScreen(items: List<String>) { // expect: DeepScreen compose=1 nest=7 params=1
    Scaffold {
        Column {
            Row {
                Box {
                    Card {
                        Column {
                            Row {
                                Text("deep")
                            }
                        }
                    }
                }
            }
        }
    }
}

// @Composable のラムダを受け取るだけの関数は、@Composable 関数ではない
@Suppress("UNUSED")
fun section(title: String, content: @Composable () -> Unit) = Unit // expect: section compose=0 params=2

@Composable fun Label(text: String) = Text(text) // expect: Label compose=1 params=1
