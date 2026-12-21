"""本地重推理互斥锁单测：同进程内同一时刻只允许一条本地推理，并发第二条快速拒绝。"""
import unittest

from adapters.local.local_lock import local_inference_lock, LocalBusyError


class TestLocalInferenceLock(unittest.TestCase):
    def test_acquire_release_and_reentrant_after_release(self):
        with local_inference_lock("测试"):
            pass
        # 释放后可再次获取
        with local_inference_lock("测试2"):
            pass

    def test_second_non_blocking_rejected(self):
        with local_inference_lock("持有中"):
            with self.assertRaises(LocalBusyError):
                with local_inference_lock("并发第二条"):
                    pass

    def test_lock_released_after_error(self):
        with self.assertRaises(RuntimeError):
            with local_inference_lock("出错"):
                raise RuntimeError("模拟推理失败")
        # 异常后锁已释放，可重新获取
        with local_inference_lock("恢复后"):
            pass


if __name__ == "__main__":
    unittest.main()
