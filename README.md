# 352 X83 空气净化器 · Home Assistant 集成

把 352 X83 接入 Home Assistant 后，可以开关净化器、调风速、切换自动／强力／睡眠模式、单独关闭显示灯，也可以读取 PM2.5 和设备在线状态。

这是一个非官方集成，目前只支持 **X83**。新安装默认选择局域网，也可以选择 352Life 云端。Home Assistant 版本使用 2026.10.2 验证。

## 局域网安装

1. 下载此仓库，把整个 `custom_components/life352_x83/` 目录复制到 Home Assistant 配置目录的 `custom_components/` 下。
2. 重启 Home Assistant。在「设置 → 设备与服务 → 添加集成」搜索 **352-life**，选择「局域网」。
3. 填净化器的局域网 IPv4 地址和 MAC 地址。可以在路由器的在线设备列表查询，建议给净化器绑定固定 IP。保存前，插件会通过 UDP `11530` 读取一次状态，确认地址对应的是这台 X83。

已经添加过云端设备时，打开「设置 → 设备与服务 → 352-life → 配置」，选择「局域网」，填写 IP 并保存。插件会沿用原来的 MAC、设备和实体，现有仪表盘和自动化可以继续用。在同一页面可以切回云端。局域网模式使用本地 UDP，云端账号和续登设置只在选择云端时使用。

局域网接入思路参考了 [aexyun 的 X83 本地接入帖](https://bbs.hassbian.com/thread-32155-1-1.html)。

## 云端安装前准备

- **一个 352Life 备用账号。** 用主账号在 352Life App 里把净化器分享给备用账号。备用账号下要能看到这台 X83，且只有一台 X83。Home Assistant 登录时会让**同一账号**在 352Life App 里的登录失效，日常使用 App 可以继续用主账号。
- **项目脚本支持的 352Life Android 安装包。** 352 的旧接口要求签名，脚本会从指定的 352Life 1.8.1 安装包生成签名文件。同为 1.8.1 的安装包也可能不同，可以用 [脚本](scripts/create_private_credentials.py) 中的 `APK_SHA256` 核对。

## 云端安装

### 1. 下载代码，生成签名文件

在装有 Git 和 Python 3 的电脑上运行。把示例中的 APK 路径换成你手上的文件路径。

```bash
git clone https://github.com/cool-conan/hass-352-life-x83.git
cd hass-352-life-x83
python3 scripts/create_private_credentials.py --apk "/path/to/352Life.apk"
```

成功后，仓库下会出现 `private/life352_x83_private.json`。这是给 352 接口签名用的文件，请留在自己的设备上。

### 2. 复制文件到 Home Assistant

下表里的 `/config` 指 Home Assistant 的配置目录，也就是放 `configuration.yaml` 的地方。Docker 安装需要找到宿主机上挂载到 `/config` 的目录。`.storage` 是隐藏目录。

| 从下载的仓库复制 | 放到 Home Assistant |
| --- | --- |
| 整个 `custom_components/life352_x83/` 目录 | `/config/custom_components/life352_x83/` |
| `private/life352_x83_private.json` | `/config/.storage/life352_x83_private.json` |

复制后确认 `manifest.json` 就在 `/config/custom_components/life352_x83/` 下。把签名文件的权限设为 `0600`，并确认运行 Home Assistant 的用户能读到它。

### 3. 在 Home Assistant 里登录

重启 Home Assistant，打开「设置 → 设备与服务 → 添加集成」，搜索 **352-life**，选择「云端」，输入备用账号的手机号和密码。添加成功后，「352-life」下面会出现空气净化器、显示灯光、PM2.5 和连接状态四个实体。

## 日常使用

净化器实体负责开关、1–6 档风速和模式切换。显示灯光是单独的开关，可以放进仪表盘或自动化。Home Assistant 收到设备确认后才更新控制状态。遇到连接超时或断开，插件会重连并补试一次。

### 登录过期和自动续登

默认情况下，登录过期后可以在「设置 → 设备与服务 → 352-life」里点「重新认证」。

想让 Home Assistant 自动处理，可以打开「352-life → 配置 → 云端」，开启「自动重新登录」，再输入一次备用账号密码。日常控制沿用已保存的登录会话。352 云端拒绝旧会话，或本地缺少会话时，插件才会尝试用密码重新登录。普通断线会先重连。网络原因导致自动登录失败时，至少等 15 分钟再试。如果 352 拒绝密码登录请求，至少等 1 小时。

开启后，密码会以明文保存在 Home Assistant 的 `/config/.storage/life352_x83_credentials/` 下。目录权限为 `0700`，密码文件权限为 `0600`。能读取 Home Assistant 配置或备份的管理员仍可能看到密码。升级时会迁移旧密码文件。关掉自动续登或删除集成会删除密码文件。

### 接入 Apple 家庭

通过 Home Assistant 的 HomeKit Bridge，可以把净化器作为空气净化器配件添加到 Apple 家庭，控制开关、切换自动和手动、调风速，也可以查看 PM2.5 和空气质量。强力和睡眠各有一个开关，显示灯光也可以单独桥接。

如果从早期版本升级，仪表盘和自动化里引用的旧电源、模式、风速实体需要改成新的净化器实体。Apple 家庭里如果还留着旧配件，可以在 Home Assistant 运行 `homekit.reset_accessory`，或重新添加对应配件。

## 常见问题

| 看到的现象 | 可以先检查什么 |
| --- | --- |
| 添加集成时搜不到「352-life」 | 检查安装目录有没有多嵌套一层，确认直接打开 `/config/custom_components/life352_x83/manifest.json` 能看到文件，再重启 Home Assistant。 |
| 提示签名文件缺失或无效 | 检查文件是否放到了 `/config/.storage/life352_x83_private.json`、权限是否为 `0600`，以及 Home Assistant 是否能读到它。如果脚本提示 APK 校验不符，需要换用支持的安装包。 |
| 登录成功，但找不到净化器 | 用备用账号登录 App，确认账号能看到共享的 X83，且只看到一台 X83。 |
| 提示身份验证过期 | 在集成页面重新认证。如果已开启自动续登，先确认保存的密码仍有效，再看日志里的重试间隔。 |
| 局域网没有回包 | 在路由器确认净化器的当前 IP 和 MAC，检查 HA 与净化器之间是否可达，以及 HA 主机上的 UDP `11530` 是否被其他程序占用。 |
| 云端一直离线或刷新失败 | 先确认净化器在 352Life App 里是否在线，再检查 Home Assistant 能否连接 `wifi.352air.com:11591`。 |
| 点了开关，状态没有变 | 插件需要等到净化器回报所请求的状态。日志里如果出现 `did not confirm`，表示这次没有收到确认，可以先检查设备实际状态。 |

排查时可以在「设置 → 系统 → 日志」搜索 `life352_x83`。分享日志或诊断文件前，请检查其中有没有账号、密码、会话令牌或签名文件内容。

手动登录每次启动 Home Assistant 后只会向 352 发出一次密码请求。如果请求已经失败，先检查账号和密码，再重启后重试。

## 卸载

在「设置 → 设备与服务」删除「352-life」，然后删除 `/config/custom_components/life352_x83/`。如果这套部署不再使用签名文件，也可以单独删除 `/config/.storage/life352_x83_private.json`。

## 开发与测试

在装有 Home Assistant 2026.10.2 的 Python 环境中，从仓库根目录运行。要跑 HomeKit 测试，还需要安装 Home Assistant 的 HomeKit Bridge 依赖。

```bash
python -m unittest discover -s tests -v
```

[MIT License](LICENSE)
