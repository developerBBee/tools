package com.example.dc

import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.ViewModel
import io.realm.RealmObject
import javax.inject.Inject
import javax.inject.Singleton

data class AlreadyData(val a: Int) // skip: data
@JvmInline
value class Id(val raw: Long) // skip: value
enum class Color(val rgb: Int) { RED(0xff0000) } // skip: enum
annotation class Marker(val name: String) // skip: annotation
sealed class Result(val code: Int) // skip: sealed
abstract class Shape(val sides: Int) // skip: abstract
open class Extensible(val a: Int) // skip: open

class Counter(var count: Int) // skip: var
class BodyVar(val a: Int) { // skip: var
    var b = 0
}
class LateVar { // skip: var
    lateinit var name: String
}
class Empty // skip: noprops
class OnlyFunctions { // skip: noprops
    fun run() = Unit
}

class MainActivity : AppCompatActivity() // skip: framework
class MainViewModel(val repo: Api) : ViewModel() // skip: framework
open class BaseActivity : AppCompatActivity() // skip: open
class ChildActivity(val x: Int) : BaseActivity() // skip: framework
class MyError(val reason: String) : RuntimeException(reason) // skip: framework
class JavaBased(val a: Int) : LegacyBase() // skip: framework

open class Dog(val name: String) : RealmObject() // skip: open
class RealmCat(val name: String) : RealmObject() // skip: realm

class Service2 @Inject constructor(private val api: Api) // skip: di
@Singleton
class Cache(val size: Int) // skip: di

class Outer2 { // skip: noprops
    inner class In(val a: Int) // skip: inner
}

class Exotic(val a: Int) : Marked // skip: option

interface Marked
@Excluded
class AnnotatedOut(val a: Int) // skip: option
annotation class Excluded // skip: annotation
