# 顺丰资源手机节点自动更新

该项目把顺丰资源公开视频里的每日四位暗号自动转换成两个固定订阅地址：

- `public/clash.yaml`：Android Clash / Mihomo 主用配置。
- `public/v2ray.txt`：Android v2rayNG 备用订阅。

处理链路：

```text
YouTube 频道 RSS
  → 定位最新“免费节点更新”视频
  → 下载 360p 低清视频
  → RapidOCR 读取烧录字幕
  → 只提取“今天的密码/暗号”附近四位数
  → SFZY Worker 单次验证
  → 下载当天 Clash 与 V2ray 文件
  → YAML/节点校验及移动端安全加固
  → 原子替换固定订阅
```

系统不会枚举密码。如果 OCR、接口、Google Drive 或配置校验任一步失败，现有订阅文件不会被覆盖。

## 一键云端运行（推荐）

1. 在 GitHub 创建一个**公开仓库**，把本目录内容推送到仓库的 `main` 分支。
2. 打开仓库 `Settings → Pages`，将 Source 设为 **GitHub Actions**。这是 GitHub 要求的一次性设置，内置 `GITHUB_TOKEN` 无权代替仓库所有者启用 Pages。
3. 打开 `Actions → Update mobile subscriptions → Run workflow`，手动运行第一次。
4. 成功后，订阅首页通常是：

   ```text
   https://你的GitHub用户名.github.io/仓库名/
   ```

5. 后续工作流会在北京时间 08:15、10:15、12:15、14:15、16:15 检查新视频；同一视频不会重复处理。

GitHub Pages 尚未启用时，也可以临时使用 Raw 地址：

```text
https://raw.githubusercontent.com/你的GitHub用户名/仓库名/main/public/clash.yaml
https://raw.githubusercontent.com/你的GitHub用户名/仓库名/main/public/v2ray.txt
```

这些文件来自公开免费资源，但 URL 仍建议只在自己的设备中使用。不要把私人付费订阅合并进公开仓库。

## Android Clash Meta for Android

1. 打开“配置 / Profiles”。
2. 点 `+`，选择 `URL`。
3. 名称填写 `顺丰每日自动`。
4. URL 填写 Pages 首页中 `clash.yaml` 的完整地址。
5. 自动更新间隔填写 `360` 分钟。
6. 保存并选中该配置，模式使用 `Rule / 规则`。
7. Android 系统中允许该应用后台数据、自启动，并把电池策略设为“不受限制”。

配置包含自动优选、故障转移、AI 服务和原站媒体分组；移动端版本会关闭局域网监听，并把外部控制器限制在 `127.0.0.1`。

## Android v2rayNG

在 v2rayNG 的“订阅分组设置”中添加 `v2ray.txt` 完整地址，然后执行“更新订阅”。v2rayNG 作为备用即可；完整规则和策略组由 Clash 配置提供。

## 本机测试

Windows 会自动读取系统代理设置，例如正在运行的 v2rayN `127.0.0.1:10808`。

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m sfzy_mobile doctor
python -m sfzy_mobile update --output public --state state/state.json --force
```

如果不使用代理：

```powershell
python -m sfzy_mobile doctor --proxy none
```

只有在已从发布者合法取得当天暗号、且需要诊断 OCR 时，才使用一次性覆盖参数：

```powershell
python -m sfzy_mobile update --force --code 1234
```

## 输出与安全回退

- `public/status.json`：最近一次成功更新时间、来源视频、节点数量和文件哈希，不记录暗号或 Drive ID。
- `state/state.json`：用于避免重复处理同一视频。
- 所有远程内容先下载到临时目录，全部验证通过后才原子替换正式订阅。
- 免费公共节点不保证隐私、速度或长期有效，不建议用于支付、银行等敏感业务。
