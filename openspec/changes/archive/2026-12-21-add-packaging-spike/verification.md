# 验收记录

> 设计阶段骨架。实现文件与测试证据列在实施后填写；未运行的项写“未运行”，不预填结果。

| OpenSpec 需求／场景 | 图文件与节点／路径 | 实现文件与符号 | 测试证据与结果 |
| --- | --- | --- | --- |
| 后台进程自检／自检全部通过 | design.md `B_SELFTEST` → `B_CHECKS` → `B_PASS`；时序图 | `packaging/sidecar_entry.py`（预期） | 未运行 |
| 后台进程自检／单项失败 | design.md `B_CHECKS` → `B_FAIL_RUN` | `packaging/sidecar_entry.py`；`tests/test_sidecar_selftest.py`（预期） | 未运行 |
| 后台进程自检／健康检查超时 | 时序图 `GET /` | `packaging/sidecar_entry.py`（预期） | 未运行 |
| 自检数据隔离／自检后用户数据不变 | 数据流图 `D_TMP` | `packaging/sidecar_entry.py`（预期） | 未运行 |
| 打包产物约束／产物检查通过 | design.md `B_INSPECT` | `packaging/inspect_dist.sh`（预期） | 未运行 |
| 打包产物约束／引用了本机第三方库 | design.md `B_INSPECT` → `B_FAIL_INSPECT` | `packaging/inspect_dist.sh`（预期） | 未运行 |

## 结论

未完成。
