# 一同记账程序原型

本项目根据实验二的 UML 设计实现多人共享记账原型，使用 Python 3 标准库和 SQLite。

## 运行环境

- Python 3.11 或更高版本
- 无第三方运行依赖

## 快速验证

```powershell
python main.py demo
```

## 实验四验证

```powershell
python -m pytest tests -v --cov=yitong --cov-report=term-missing
python -m compileall -q .
```

本次实验补充了输入异常、时区筛选、CSV 文本安全、令牌前缀和日志导出审计的回归测试。实验四静态分析记录位于上一级目录的 `analyze/`，测试记录位于 `test/`，CI 配置位于项目根目录的 `.github/workflows/`。

