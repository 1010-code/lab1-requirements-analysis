# 实验四测试记录说明

## 目录内容

- `test_services.py`：25 条单元测试，覆盖登录、权限、记录、更正、结算、导出和本次修复的异常输入。
- `test_integration.py`：1 组集成测试，连接 AuthService、LedgerService、RecordService、SettlementService、ReportingService 和 AuditService，共至少 5 个模块。
- `fuzz_test.py`：Python 自建随机输入模糊测试脚本，使用固定随机种子，包含令牌前缀和非法分摊回归场景。
- `fuzz-result.json`：模糊测试结果。
- `pytest-output.txt`：pytest 运行记录。
- `coverage.txt`：覆盖率运行记录。
- `ci-local-run.txt`：GitHub Actions 配置的本地等效运行记录。
- `ci-status.json`：本地和 GitHub Actions 状态说明。
- `github-actions-success.png`、`github-actions-job-success.png`：GitHub Actions 成功运行截图。

## 本地验证

```powershell
python -m pytest tests -v --cov=yitong --cov-report=term-missing
python test/fuzz_test.py
```

## 说明

Windows 环境没有可直接使用的 AFL++ 入口，因此使用 Python 自建随机输入 harness 完成本项目输入层的模糊测试。测试不追求替代 AFL++ 的覆盖率引导能力，主要用于检查无效金额、时间、请求号和非法分摊值是否会引发未处理异常。
