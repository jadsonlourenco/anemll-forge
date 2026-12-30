#!/usr/bin/env python3
"""Regenerate phase_vmean.bin (mu_V calibration table) from KV8 *.q4state checkpoints.

PhaseQ3 stores V as H64(V - mu_V) per 64-dim block.  This script averages the
decoded V rows of existing kv8 prefix checkpoints so the PhaseQ3 codec can
subtract the per-slot, per-kv-head, per-dim mean before the H64 rotation.

Output layout (float32, little-endian, 22,528 bytes total):
  shape [11 slots][2 kv heads][256 dims], slot-major:
  index = q * 2048 + h * 256 + d
  (offset bytes = q * 2048 + h * 1024 + d * 4)

q4state KV8 payload layout per slot q (from q4h_m4_save_prefix_state, version = 2 | (3 << 8)):
  K int8  [pos][2][256]         : pos * 512 bytes
  V int8  [pos][2][256]         : pos * 512 bytes
  K scale float32 [pos][2]      : pos * 8 bytes
  V scale float32 [pos][2]      : pos * 8 bytes
  total per slot = pos * 1040 bytes, 11 slots, placed after the GDN/prefix blobs.

Usage:
  make_phase_vmean.py [--checkpoints DIR] [--out PATH] [--min-size BYTES]
Defaults: DIR=$HOME/.anemll-forge/weights/anemll-qwen4-coreai-ane/q4_prefix_cache/srv
          PATH=./phase_vmean.bin  MIN_SIZE=300000000
"""
import argparse
import glob
import os
import struct

import numpy as np

Q4STATE_MAGIC = 0x54533451
KV8_FORMAT = 3
PER_TOK_PER_SLOT = 1040  # 512 K + 512 V + 8 K scale + 8 V scale


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--checkpoints", default=os.path.expanduser(
        "~/.anemll-forge/weights/anemll-qwen4-coreai-ane/q4_prefix_cache/srv"))
    ap.add_argument("--out", default="phase_vmean.bin")
    ap.add_argument("--min-size", type=int, default=300_000_000)
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.checkpoints, "*.q4state")), key=os.path.getsize)
    sums = np.zeros((11, 2, 256), dtype=np.float64)
    ntok = 0
    used = 0
    for path in files:
        sz = os.path.getsize(path)
        if sz < args.min_size:
            continue
        with open(path, "rb") as f:
            hdr = f.read(80)
            data = f.read()
        magic = struct.unpack("<I", hdr[0:4])[0]
        ver = struct.unpack("<I", hdr[4:8])[0]
        pos = struct.unpack("<i", hdr[8:12])[0]
        nqsa = struct.unpack("<I", hdr[48:52])[0]
        if magic != Q4STATE_MAGIC or (ver >> 8) != KV8_FORMAT or nqsa != 11 or pos < 64:
            continue
        kvs = sz - nqsa * pos * PER_TOK_PER_SLOT
        idx = np.linspace(0, pos - 1, min(2048, pos)).astype(int)
        for q in range(11):
            off = kvs + q * pos * PER_TOK_PER_SLOT
            v_off = off + pos * 512
            vs_off = off + pos * 1024 + pos * 8
            V = np.frombuffer(data[v_off:v_off + pos * 512], dtype=np.int8).reshape(pos, 2, 256).astype(np.float32)
            vs = np.frombuffer(data[vs_off:vs_off + pos * 8], dtype=np.float32).reshape(pos, 2)
            sums[q] += (V[idx] * vs[idx][:, :, None]).sum(0)
        ntok += len(idx)
        used += 1

    if used == 0:
        raise SystemExit("no valid KV8 q4state checkpoints found in %s" % args.checkpoints)
    mu = (sums / ntok).astype(np.float32)
    assert mu.shape == (11, 2, 256)
    with open(args.out, "wb") as f:
        f.write(mu.tobytes(order="C"))
    print("files used", used, "tokens", ntok, "bytes", os.path.getsize(args.out))
    print("per-slot |mean|:", " ".join("%.4f" % float(np.abs(mu[q]).mean()) for q in range(11)))


if __name__ == "__main__":
    main()
