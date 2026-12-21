#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
check_env.py -- YOLOX / PyTorch environment health check.

Purpose-built for an RTX 5060 Laptop (Blackwell, sm_120) on Windows:
`torch.cuda.is_available()` alone is NOT enough, because a GPU can report
available while every kernel launch fails with "no kernel image is
available for execution on the device". This script therefore also runs a
real convolution (forward + backward) and an fp16 matmul on the GPU.

Usage:
    python yolox\\scripts\\check_env.py
Exit code 0 = all good, 1 = something is broken.
"""

from __future__ import print_function

import platform
import sys

OK = []
BAD = []


def row(key, value):
    print("{:<22}{}".format(key, value))


def check(key, value, ok=True, detail=""):
    row(key, value)
    if ok:
        OK.append(key)
    else:
        BAD.append("{}: {} {}".format(key, value, detail).strip())


def main():
    print("=" * 72)
    print("YOLOX environment check")
    print("=" * 72)
    row("python", sys.version.split()[0])
    row("executable", sys.executable)
    row("platform", platform.platform())
    print("-" * 72)

    # ---------------- torch ----------------
    try:
        import torch
    except Exception as exc:  # noqa: BLE001
        print("FATAL: cannot import torch -> {}: {}".format(type(exc).__name__, exc))
        print("Hint: activate the env first: conda activate yolox")
        return 1

    row("torch", torch.__version__)
    row("torch.version.cuda", torch.version.cuda)
    try:
        row("cudnn", torch.backends.cudnn.version())
    except Exception:
        row("cudnn", "n/a")

    is_cpu_build = torch.version.cuda is None
    if is_cpu_build:
        check(
            "cpu-only build?",
            "YES -- this is a CPU wheel",
            ok=False,
            detail="reinstall torch from the cu128 index with the +cu128 local version",
        )
    else:
        row("cpu-only build?", "no (CUDA wheel)")

    arch_list = []
    try:
        arch_list = list(torch.cuda.get_arch_list())
        row("arch_list", ",".join(arch_list) if arch_list else "(empty)")
    except Exception as exc:
        row("arch_list", "n/a ({})".format(exc))

    # ---------------- cuda devices ----------------
    avail = torch.cuda.is_available()
    check("cuda available", avail, ok=avail, detail="-> driver/torch mismatch, see docs/02-install.md")
    if not avail:
        print("-" * 72)
        print("GPU unusable. Cannot continue GPU checks.")
        return 1

    cap = None
    for i in range(torch.cuda.device_count()):
        p = torch.cuda.get_device_properties(i)
        cap = (p.major, p.minor)
        row(
            "gpu[{}]".format(i),
            "{} | sm_{}{} | {:.2f} GB | cc {}.{}".format(
                p.name, p.major, p.minor, p.total_memory / 1024.0 ** 3, p.major, p.minor
            ),
        )

    tag = "sm_{}{}".format(cap[0], cap[1]) if cap else None
    if tag and arch_list:
        has_arch = tag in arch_list
        check(
            "kernel for " + tag,
            "present" if has_arch else "MISSING",
            ok=has_arch,
            detail="-> torch was not built for this GPU, reinstall the cu128 wheel",
        )

    # ---------------- real kernel smoke test ----------------
    try:
        dev = torch.device("cuda:0")
        x = torch.randn(2, 3, 128, 128, device=dev)
        conv = torch.nn.Conv2d(3, 8, 3, padding=1).to(dev)
        y = conv(x)
        y.sum().backward()
        torch.cuda.synchronize()
        row("conv fwd+bwd", "ok  (out {})".format(tuple(y.shape)))
    except Exception as exc:  # noqa: BLE001
        check("conv fwd+bwd", "FAILED", ok=False, detail=str(exc).splitlines()[0])
        BAD.append("conv: " + str(exc).splitlines()[0])

    try:
        a = torch.randn(512, 512, device="cuda", dtype=torch.float16)
        b = torch.randn(512, 512, device="cuda", dtype=torch.float16)
        _ = a @ b
        torch.cuda.synchronize()
        row("fp16 matmul", "ok  (tensor cores)")
    except Exception as exc:  # noqa: BLE001
        check("fp16 matmul", "FAILED", ok=False, detail=str(exc).splitlines()[0])

    try:
        free_b, total_b = torch.cuda.mem_get_info()
        row("vram free/total", "{:.2f} / {:.2f} GB".format(free_b / 1024.0 ** 3, total_b / 1024.0 ** 3))
    except Exception:
        pass

    # ---------------- third-party packages ----------------
    print("-" * 72)
    pkgs = [
        ("torchvision", "torchvision"),
        ("numpy", "numpy"),
        ("cv2", "opencv-python"),
        ("pycocotools", "pycocotools"),
        ("loguru", "loguru"),
        ("thop", "thop"),
        ("tabulate", "tabulate"),
        ("psutil", "psutil"),
        ("onnx", "onnx"),
        ("onnxruntime", "onnxruntime"),
        ("tensorboard", "tensorboard"),
    ]
    for mod, name in pkgs:
        try:
            m = __import__(mod)
            row(name, getattr(m, "__version__", "installed"))
        except Exception as exc:  # noqa: BLE001
            row(name, "MISSING ({})".format(type(exc).__name__))

    try:
        import torchvision

        tv_major_minor = ".".join(torchvision.__version__.split(".")[:2])
        torch_mm = ".".join(torch.__version__.split("+")[0].split(".")[:2])
        pair = {"2.7": "0.22", "2.8": "0.23", "2.9": "0.24", "2.10": "0.25", "2.11": "0.26"}
        want = pair.get(torch_mm)
        if want and tv_major_minor != want:
            row("pairing", "MISMATCH torch {} vs torchvision {} (expected 0.{})".format(torch_mm, tv_major_minor, want.split(".")[1]))
    except Exception:
        pass

    # ---------------- yolox ----------------
    print("-" * 72)
    try:
        import yolox

        row("yolox", getattr(yolox, "__version__", "?"))
        from yolox.utils import postprocess  # noqa: F401

        row("yolox.utils", "import ok")
        row("yolox._C", "not built (expected on Windows / uses pycocotools fallback)")
    except Exception as exc:  # noqa: BLE001
        check("yolox", "IMPORT FAILED", ok=False, detail=str(exc))
        print("Hint: cd yolox && python -m pip install -e . --no-deps --no-build-isolation")

    # ---------------- summary ----------------
    print("=" * 72)
    if BAD:
        print("RESULT: FAIL")
        for b in BAD:
            print("  - " + b)
        return 1
    print("RESULT: PASS")
    print("PASS: conv fwd/bwd + fp16 matmul OK on GPU")
    return 0


if __name__ == "__main__":
    sys.exit(main())
