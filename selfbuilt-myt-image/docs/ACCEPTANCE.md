# 自建镜像验收清单

## A. 魔云腾宿主验收

- `POST /android/pullImage` 成功。
- `GET /android/image?imageName=...` 能看到自建镜像。
- 指定测试坑位没有 running 云机。
- `POST /android` 能创建云机。
- `GET /android?name=...` 显示 `status=running`。
- 返回端口映射中能看到 `9082/tcp` 和 `5555/tcp`。

## B. Agent 验收

把下面的 `HOST` 和 `PORT` 换成烟测云机的主机 IP 和 9082 映射端口：

```bash
curl "http://HOST:PORT/health"
curl "http://HOST:PORT/clipboard"
curl "http://HOST:PORT/proxy"
curl "http://HOST:PORT/modifydev?cmd=6&cmdline=echo%20ready"
curl "http://HOST:PORT/snapshot?quality=80" -o /tmp/selfbuilt-snapshot.png
```

通过标准：

- `/health` 返回 `ready=true`。
- `/modifydev?cmd=6` 输出包含 `ready`。
- `/snapshot` 下载到非空 PNG。

## C. Android 基础验收

```bash
adb connect HOST:ADB_PORT
adb -s HOST:ADB_PORT shell getprop ro.build.version.release
adb -s HOST:ADB_PORT shell pm list packages | head
adb -s HOST:ADB_PORT shell input keyevent 3
```

通过标准：

- ADB 能连接。
- `getprop` 有安卓版本。
- `pm list packages` 能返回包名。
- `input` 命令不报错。

## D. 小红书预装验收

第一版镜像可先不预装小红书。若后续预装，验收：

```bash
adb -s HOST:ADB_PORT shell pm path com.xingin.xhs
adb -s HOST:ADB_PORT shell monkey -p com.xingin.xhs 1
```

通过标准：

- 能查到 `com.xingin.xhs` 安装路径。
- App 能被拉起。

## E. 接入现有系统前置条件

- 不使用生产账号。
- 不使用生产坑位。
- 有独立测试配置文件。
- 先跑 `--init-only`。
- 只在 A-D 全部通过后，才允许测试注册。
