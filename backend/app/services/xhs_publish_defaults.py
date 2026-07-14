from __future__ import annotations

# 发布选图固定方案：把本篇素材放到 Camera 顶部的 00_codexpub_* 文件。
# Camera 在新注册环境里比新建 CodexPub 相册稳定；脚本会先清理同前缀旧文件，
# 再按 01/02/... 顺序 touch 成最新，保证 01（文件夹第一张）就是封面。
DEFAULT_PUBLISH_REMOTE_ALBUM_DIR = "/sdcard/DCIM/Camera"
DEFAULT_PUBLISH_ALBUM_NAME = "Camera"
