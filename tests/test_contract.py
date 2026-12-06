#!/usr/bin/env python
"""CI 契约测试：验证 exp04 的惰性依赖契约成立。

契约（README「已知边界」中承诺）：
本机的写作系统筛子（core/sieve.py、core/creative_kit.py）**不在本仓库内**，
语料同样不随仓库分发。因此脚本必须在 import 期不依赖它们，
只有在真正做实测时才惰性加载，且缺失时要给出**可读诊断**（RuntimeError），
而不是抛 ModuleNotFoundError 栈崩。

这个测试让该契约可被外部复现与持续验证，而不是只写在文档里。
"""
import importlib.util
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "exp04_reverse_acceptance.py"


def load_module():
    spec = importlib.util.spec_from_file_location("exp04_under_test", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    mod = load_module()

    # 1) import 期不得触发本机依赖（这是 CI 之前变红的根因）
    assert "core" not in sys.modules, \
        "import 期不应加载本机 core 模块（会破坏 CI 可移植性）"

    # 2) 惰性加载在缺失时须抛可读 RuntimeError
    mod.WB = Path("/nonexistent-wb-for-ci-assert")
    try:
        mod.load_sieve()
    except RuntimeError as e:
        msg = str(e)
        assert "未找到本机写作系统目录" in msg, f"诊断信息不清晰：{msg}"
        assert "--help" in msg, "诊断信息应提示可行的替代操作"
    else:
        raise AssertionError("缺少本机依赖时必须抛 RuntimeError")

    # 3) CLI 必须可用（参数解析不依赖任何外部依赖）
    sys.argv = ["exp04_reverse_acceptance.py", "--help"]
    try:
        mod.main()
    except SystemExit as e:
        assert e.code == 0, f"--help 应正常退出，实际 code={e.code}"

    print("  contract OK: lazy-dep, readable diagnostic, CLI independent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
