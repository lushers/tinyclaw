#!/usr/bin/env python3
"""
tests/run_tests.py - 运行所有单元测试

用法：
    python tests/run_tests.py          # 运行全部
    python tests/run_tests.py -v       # 详细输出
    python -m unittest tests.test_file_tools -v   # 运行单个模块
"""

import sys
import unittest

TEST_MODULES = [
    "tests.test_file_tools",
    "tests.test_bash_tool",
    "tests.test_web_tools",
    "tests.test_validate_args",
    "tests.test_message_tool",
    "tests.test_skills_loader",
    "tests.test_mcp_tool",
    "tests.test_workspace",
]

if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv else 1
    import os
    start_dir = os.path.dirname(__file__)
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=start_dir, pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=verbosity)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
