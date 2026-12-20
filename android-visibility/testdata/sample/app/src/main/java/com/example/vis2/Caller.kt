package com.example.vis2

import com.example.core.Engine
import com.example.core.format
import com.example.vis.topUsedElsewhere
import com.example.vis.useModels

fun callAll() = format(1) + topUsedElsewhere() + useModels() + Engine().run() // expect: unused
