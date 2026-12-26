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
android.api = 33
android.minapi = 21
android.sdk = 33
android.ndk = 25b
android.build_tools = 33.0.2
android.accept_sdk_license = True
android.permissions = READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE
android.allow_backup = True

[buildozer]
log_level = 2
warn_on_root = 0


