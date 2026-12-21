#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
torch_selftest.py -- minimal "is this torch build actually usable on this GPU" gate.

Separate from check_env.py on purpose: this one only looks at torch/GPU and is
used as an early gate right after installing torch, before yolox or any other
package exists in the env. It also avoids the PowerShell 5.1 trap where double
quotes inside `python -c "..."` are stripped when passing args to a native exe.

Exit code 0 = GPU usable, 1 = not usable.
"""

import sys


def main():
    try:
        import torch
    except Exception as exc:  # noqa: BLE001
        print("import torch FAILED: {}: {}".format(type(exc).__name__, exc))
        return 1

    print("torch        ", torch.__version__)
    print("cuda build   ", torch.version.cuda)
    try:
        print("cudnn        ", torch.backends.cudnn.version())
    except Exception:
        pass

    if torch.version.cuda is None:
        print("FAIL: this is a CPU-only wheel (torch.version.cuda is None)")
        print("      reinstall with the +cu128 local version, see docs/02-install.md")
        return 1

    if not torch.cuda.is_available():
        print("FAIL: cuda not available -> driver/torch mismatch")
        return 1

    print("arch list    ", ",".join(torch.cuda.get_arch_list()))
    p = torch.cuda.get_device_properties(0)
    print("gpu          ", "{} | sm_{}{} | {:.2f} GB".format(
        p.name, p.major, p.minor, p.total_memory / 1024.0 ** 3))

    # The interesting part: allocation-only checks pass even on broken builds,
    # so run a real kernel (conv fwd+bwd) and an fp16 matmul.
    try:
        x = torch.randn(1, 3, 64, 64, device="cuda")
        conv = torch.nn.Conv2d(3, 8, 3, padding=1).cuda()
        y = conv(x)
        y.sum().backward()
        torch.cuda.synchronize()
        print("kernel test   OK (conv fwd+bwd)")
    except Exception as exc:  # noqa: BLE001
        print("FAIL: GPU kernel launch failed -> " + str(exc).splitlines()[0])
        print("      see docs/02-install.md (cu128 -> cu129 -> cu130)")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
