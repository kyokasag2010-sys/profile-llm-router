# Profile LLM Router

[English](README.md) · Python 3.11 及以上 · [MIT](LICENSE)

这是一个在本机运行的单轮文本路由器。你可以按任务指定模型顺序和总超时时间，先用模拟故障检查请求会发给谁，再接入真实模型。

例如，摘要任务可以在主模型限流后使用备用模型。内部任务只配置一个目标，即使调用方允许切换，请求也只会发给这个目标。

## 先做一次离线演练

在仓库根目录执行以下命令。首次安装需要下载依赖，安装后的演练无需密钥或外网。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
profile-router rehearse examples/routes.toml summary 429 200 --allow-fallback
```

输出中的 `attempts` 会显示主目标 `fast` 返回 429，备用目标 `backup` 返回 200。
把 429 改成 401，路由器会立即停止。去掉 `--allow-fallback` 也会停止。
将任务换成 `internal` 时，即使允许切换，也只能使用 `fast`。

还可以运行 `python examples/smoke.py`。它在本机临时端口启动路由器和模拟模型服务，验证两种接口的请求与响应，完成后自动退出。

## 接入真实服务

1. 将 [示例配置](examples/routes.toml) 复制到 `routes.local.toml`，替换示例地址和模型名。地址应包含 API 版本，例如 `/v1`。只使用可信的配置。
2. 通过环境变量注入示例中的 `PRIMARY_API_KEY` 和 `BACKUP_API_KEY`。程序不会自动读入 .env 文件。启动时会检查所有目标的密钥。
3. 设置独立的客户端令牌，启动服务。

```sh
export ROUTER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
profile-router serve routes.local.toml --port 8765
```

在能读取同一个 ROUTER_TOKEN 的客户端进程里调用。真实请求可能产生费用。

```sh
curl --fail-with-body http://127.0.0.1:8765/chat \
  -H "Authorization: Bearer $ROUTER_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"task_profile_id":"summary","message":"用一句话解释超时机制。","use_fallback":true}'
```

## 哪些请求会切换模型

默认只尝试第一个目标。显式设置 `use_fallback: true` 后，遇到网络故障、超时、408、429 或 5xx 才会尝试下一目标。认证错误、重定向、空回复和无效回复会终止请求。每次尝试的时限取单个目标的 `timeout_s` 和任务剩余时间中较小的值。

备用服务会收到完整的消息和系统提示。超时的请求仍然可能计费。持有令牌的客户端能使用该实例的所有任务配置。不同权限的用户应使用独立实例和令牌。请勿直接将服务暴露到公网。

当前版本仅处理单轮纯文本，暂不支持流式输出、工具调用或会话历史。详细字段和错误码见[接口说明](README.md#routing-contract)，开发和测试流程见[贡献指南](CONTRIBUTING.md)。
