# 一同记账 HTTP API（实验五）

本项目在实验三、实验四服务层基础上增加了 HTTP API。账号和认证复用 `app/yitong/auth_service.py`、`ledger_service.py`，业务记录由 `app/api.py` 的 API 适配层保存到 SQLite。服务只使用 Python 标准库，因此不需要第三方离线 wheel。

## 接口

- `GET /v1/ready`
- `POST /v1/bootstrap`
- `POST /v1/accounts`
- `GET /v1/accounts`
- `POST /v1/auth/login`
- `GET /v1/me`
- `POST /v1/auth/logout`
- `PUT /v1/accounts/{accountId}/access`
- `POST /v1/item`
- `GET /v1/item`
- `PATCH /v1/item`
- `DELETE /v1/item`

## 本地运行

```powershell
$env:COURSE_BOOTSTRAP_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:DATA_DIR = "$PWD\data"
python -m app.main
```

服务默认监听 `0.0.0.0:8080`，业务数据库保存在 `DATA_DIR/yitong.sqlite3`。容器中 `DATA_DIR=/data`，应挂载数据卷以保留账号和记录。

## 离线构建

```sh
docker build --platform linux/amd64 --network=none --pull=false -t lab5:local .
docker run --rm -p 8080:8080 -v lab5-data:/data -e COURSE_BOOTSTRAP_TOKEN lab5:local
```

基础镜像使用课程离线环境提供的 `python:3.12-slim`；`requirements.txt` 没有第三方依赖，`wheels/` 只包含说明文件。
