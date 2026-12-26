[app]
title = Anyms EDA Verifier
package.name = anymsedaverifier
package.domain = org.anyms.eda
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,bench
version = 1.0.0
requirements = python3,kivy==2.3.0,kivymd==1.2.0,plyer
orientation = portrait
fullscreen = 0
android.archs = arm64-v8a
android.permissions = READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE
android.allow_backup = True

[buildozer]
log_level = 2
warn_on_root = 0
