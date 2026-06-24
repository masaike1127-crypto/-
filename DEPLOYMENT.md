# 部署说明：让别人一直可以打开

## 为什么 `127.0.0.1` 别人打不开

`127.0.0.1` 是本机地址。你电脑上打开时，它指向你的电脑；别人打开时，它指向别人的电脑，所以别人一定打不开你的本地服务。

要让别人访问，需要一个公网地址，例如：

```text
https://i-want-to-chat.onrender.com/
```

## 推荐方案：Render Web Service

适合当前 MVP，流程相对简单：

1. 登录 Render。
2. 创建 `New Web Service`。
3. 连接 GitHub 仓库。
4. 选择当前仓库。
5. 设置：

```text
Runtime: Python
Build Command: python --version
Start Command: python peer_support_mvp.py
```

6. 环境变量：

```text
PEER_SUPPORT_HOST=0.0.0.0
```

7. 创建服务后等待部署完成。
8. Render 会给一个公网 URL，把这个 URL 发给别人即可。

## 关于“一直打开”

如果你希望别人任何时间都能打开，建议使用付费常驻实例或云服务器。

免费托管通常有这些限制：

- 长时间没人访问会休眠。
- 再次访问可能需要冷启动。
- 数据存储可能不是持久的。

正式一点的方案：

- Render 付费 Web Service
- Railway / Fly.io 等付费 Web Service
- 阿里云 / 腾讯云 / AWS / Google Cloud 的云服务器

## 当前项目已做的云部署适配

- 支持平台提供的 `PORT` 环境变量。
- 支持绑定 `0.0.0.0`。
- 提供 `render.yaml`。
- 提供 `Procfile`。

## 后续正式化建议

- 接入真实数据库，替代本地 JSON 文件。
- 增加用户登录。
- 增加 HTTPS 域名。
- 增加内容安全和举报审核。
- 增加服务监控和日志告警。
