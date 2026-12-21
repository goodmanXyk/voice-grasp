"""Keep the real worker process alive across unexpected process exits.

The worker itself handles recoverable TMS/network/robot errors.  This small
supervisor is an additional process-level safety net for faults that terminate
the Python interpreter (for example an unhandled dependency exception).
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import time
from pathlib import Path


LOG = logging.getLogger("single_arm_worker_supervisor")


def main() -> int:
    parser = argparse.ArgumentParser(description="Restart the single-arm worker after an unexpected exit")
    parser.add_argument("--restart-delay-s", type=float, default=3.0)
    args, worker_args = parser.parse_known_args()
    worker_script = Path(__file__).with_name("worker.py")
    command = [sys.executable, str(worker_script), *worker_args]
    delay = max(1.0, float(args.restart_delay_s))

    while True:
        LOG.info("启动 Worker: %s", " ".join(command))
        try:
            result = subprocess.run(command, check=False)
        except KeyboardInterrupt:
            LOG.info("收到停止信号，监督器退出")
            return 0
        except Exception:
            LOG.exception("无法启动 Worker，%ss 后重试", delay)
            time.sleep(delay)
            continue

        if result.returncode == 0:
            LOG.info("Worker 正常退出，监督器退出")
            return 0
        LOG.error("Worker 异常退出，returncode=%s，%ss 后自动重启", result.returncode, delay)
        time.sleep(delay)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(main())
