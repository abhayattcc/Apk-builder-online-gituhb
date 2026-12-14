[app]
title = ToonCraft Python
package.name = tooncraftpython
package.domain = com.tooncraft
source.dir = .
source.include_exts = py,png,jpg,kv,atlas
version = 1.0
requirements = python3,kivy==2.3.0,numpy,opencv,pillow
orientation = portrait
fullscreen = 0
android.api = 34
android.minapi = 24
android.archs = arm64-v8a
android.permissions = READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE,READ_MEDIA_IMAGES,READ_MEDIA_AUDIO

[buildozer]
log_level = 2
warn_on_root = 1