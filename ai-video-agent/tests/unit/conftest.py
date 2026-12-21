"""单测公共夹具：每个测试模块一个独立数据目录。

背景：各测试文件在 import 时就改 `AIV_DATA_DIR`，同一进程里先 import 的会被后
import 的覆盖，于是所有文件共用最后一个目录。`test_tiers_api` 会把标准档改成
68 积分 / 0 赠送且不还原，后面跑 `test_points` 时「新用户赠送」就变成 0。

`db.connect()` 每次按当前环境变量解析库路径，所以按模块设置环境变量即可隔离；
粒度必须是「模块」而不是「用例」——同文件内的用例本来就要共享自己造的库。
"""
import os
import tempfile

import pytest


@pytest.fixture(scope="module", autouse=True)
def _isolated_data_dir():
    previous = os.environ.get("AIV_DATA_DIR")
    os.environ["AIV_DATA_DIR"] = tempfile.mkdtemp(prefix="aiv-test-")
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("AIV_DATA_DIR", None)
        else:
            os.environ["AIV_DATA_DIR"] = previous
